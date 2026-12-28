"""
Этот файл служит для хранения логики работы с комментариями: добавление,
лайки/дизлайки и построение дерева ответов для статьи.
"""

from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from typing import Literal, overload
from . import scheme, user
from .scheme.base import ReactionType
import time
from sqlalchemy import Row, case, func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.orm import Session

from .. import request_status


def is_comment_not_exist(session: Session, comment_id: int) -> bool:
    """Проверяет, существует ли комментарий с указанным id. Удалённый комментарий и
    комментарий удалённой статьи считаются несуществующими (см.
    decisions/0005-soft-delete.md).

    Граница применения: использовать только когда сама строка `comments` не
    нужна, а операция идёт с другой (дочерней/связующей) таблицей (например,
    `remove_like`, `remove_dislike`, `likes_count`, `dislikes_count`, `rating`,
    `is_liked`, `is_disliked`). Если функция и так читает или изменяет
    строку/колонку `comments`, нужно делать одиночный `SELECT ... JOIN articles
    WHERE Comment.is_deleted IS FALSE AND Article.is_deleted IS FALSE` и
    проверять `row is None`.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.

    Returns:
        `True`, если комментарий недоступен, иначе `False`.
    """
    comment = (
        session.query(scheme.Comment.id)
        .join(scheme.Article, scheme.Comment.article_id == scheme.Article.id)
        .where(
            scheme.Comment.id == comment_id,
            scheme.Comment.is_deleted.is_(False),
            scheme.Article.is_deleted.is_(False),
        )
        .scalar()
    )
    return comment is None


def get_status_and_creation_date(
    session: Session, comment_id: int
) -> tuple[request_status.Status, tuple[bool, int] | None]:
    """Читает статус удаления и дату создания комментария за один SELECT.

    Используется в `backend.get_comment_data`, чтобы за одно обращение к
    `comments`/`articles` отличить отсутствующий комментарий (или комментарий
    удалённой статьи — NotFound) от мягко удалённого (заглушка `is_deleted: True`)
    и сразу получить `creation_date` без повторного запроса.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.

    Returns:
        Кортеж (`Status`, `(is_deleted, creation_date)`):
            - OK и `(is_deleted, creation_date)` — если комментарий существует
              и его статья не удалена.
            - NotFound и `None` — если комментария нет или удалена его статья.
    """
    row = (
        session.query(scheme.Comment.is_deleted, scheme.Comment.creation_date)
        .join(scheme.Article, scheme.Comment.article_id == scheme.Article.id)
        .where(
            scheme.Comment.id == comment_id,
            scheme.Article.is_deleted.is_(False),
        )
        .one_or_none()
    )
    if row is None:
        return request_status.not_found("comment with id", comment_id), None
    return request_status.Status.ok(), (bool(row[0]), int(row[1]))


def add(
    session: Session, article_id: int, parent_id: int, comment_text: str, username: str
) -> tuple[request_status.Status, int | None]:
    """Добавляет комментарий (или ответ на комментарий) к статье.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        parent_id: id родительского комментария этой же статьи, либо -1 для
            комментария верхнего уровня (в БД верхний уровень хранится как
            NULL — см. scheme.Comment.parent_id).
        comment_text: текст комментария.
        username: автор комментария.

    Returns:
        Кортеж (`Status`, int):
            - OK и id созданного комментария — при успехе.
            - InvalidParameters и `None` — если parent_id не -1 и не ссылается
              на существующий неудалённый комментарий этой статьи.
    """
    username = username.lower()
    stored_parent_id = None if parent_id == -1 else parent_id
    if stored_parent_id is not None:
        parent_exists = (
            session.query(scheme.Comment.id)
            .where(
                scheme.Comment.id == stored_parent_id,
                scheme.Comment.article_id == article_id,
                scheme.Comment.is_deleted.is_(False),
            )
            .scalar()
        )
        if parent_exists is None:
            # 422, а не 404: URL запроса существует, неверна ссылка внутри тела.
            detail = f"Cannot find comment with id: {parent_id}"
            return (
                request_status.Status.error(
                    request_status.ErrorType.InvalidParameters,
                    detail,
                    errors=[{"pointer": "/parent", "detail": detail}],
                ),
                None,
            )
    comment = scheme.Comment(
        article_id=article_id,
        author_username=username,
        text=comment_text,
        parent_id=stored_parent_id,
        creation_date=round(time.time() * 1000),
    )
    session.add(comment)
    session.flush()
    return request_status.Status.ok(), comment.id


def delete(session: Session, comment_id: int, username: str) -> request_status.Status:
    """Мягко удаляет комментарий. Идемпотентно (это DELETE): автор статьи может
    повторить вызов.

    Удалять комментарии под статьёй имеет право только автор статьи (см.
    decisions/0016-comments-inline-and-author-bans.md): автор самого комментария
    не может удалить собственную реплику под чужой статьёй.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: кто удаляет.

    Returns:
        `Status`:
            - OK — комментарий удалён.
            - NotFound — комментария нет, удалена его статья или он уже удалён
              (для всех, кроме автора статьи).
            - Forbidden — комментарий не удалён и вызывающий не автор статьи.
    """
    username = username.lower()
    row = (
        session.query(scheme.Comment, scheme.Article.author_username)
        .join(scheme.Article, scheme.Comment.article_id == scheme.Article.id)
        .where(scheme.Comment.id == comment_id, scheme.Article.is_deleted.is_(False))
        .one_or_none()
    )
    comment = row[0] if row is not None else None
    is_article_author = row is not None and row[1].lower() == username
    if comment is None or (comment.is_deleted and not is_article_author):
        return request_status.not_found("comment with id", comment_id)
    if not is_article_author:
        return request_status.Status.error(
            request_status.ErrorType.Forbidden,
            "Only the article author can delete comments",
        )
    comment.is_deleted = True
    session.flush()
    return request_status.Status.ok()


def _set_reaction(
    session: Session,
    comment_id: int,
    username: str,
    reaction_type: ReactionType,
) -> request_status.Status:
    """Создаёт или переключает реакцию пользователя на комментарий атомарным UPSERT.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: кто ставит реакцию.
        reaction_type: целевой тип реакции (LIKE или DISLIKE).

    Returns:
        `Status`:
            - OK — реакция установлена.
            - NotFound — комментарий не найден.
            - Forbidden — username является его автором.
    """
    username = username.lower()
    row = (
        session.query(scheme.Comment.author_username)
        .join(scheme.Article, scheme.Comment.article_id == scheme.Article.id)
        .where(
            scheme.Comment.id == comment_id,
            scheme.Comment.is_deleted.is_(False),
            scheme.Article.is_deleted.is_(False),
        )
        .first()
    )
    if row is None:
        return request_status.not_found("comment with id", comment_id)
    author_username = row[0]
    if author_username is not None and author_username.lower() == username:
        return request_status.Status.error(
            request_status.ErrorType.Forbidden,
            "User cannot like or dislike their own comment",
        )
    # Единый INSERT ... ON DUPLICATE KEY UPDATE в comment_reactions гарантирует
    # взаимоисключение лайка и дизлайка даже при параллельных запросах под
    # READ COMMITTED (см. decisions/0026-unified-reaction-tables.md).
    stmt = mysql_insert(scheme.CommentReaction).values(
        comment_id=comment_id,
        username=username,
        reaction_type=reaction_type.value,
    )
    stmt = stmt.on_duplicate_key_update(reaction_type=stmt.inserted.reaction_type)
    session.execute(stmt)
    session.flush()
    return request_status.Status.ok()


def _remove_reaction(
    session: Session,
    comment_id: int,
    username: str,
    reaction_type: ReactionType,
) -> request_status.Status:
    """Снимает реакцию указанного типа с комментария.

    Удаляется только строка с совпадающим `reaction_type`, чтобы снятие лайка
    не затрагивало дизлайк и наоборот.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: чья реакция снимается.
        reaction_type: удаляемый тип реакции (LIKE или DISLIKE).

    Returns:
        `Status`:
            - OK — реакции указанного типа нет.
            - NotFound — комментарий не найден.
    """
    username = username.lower()
    if is_comment_not_exist(session, comment_id):
        return request_status.not_found("comment with id", comment_id)
    session.query(scheme.CommentReaction).where(
        scheme.CommentReaction.comment_id == comment_id,
        scheme.CommentReaction.username == username,
        scheme.CommentReaction.reaction_type == reaction_type.value,
    ).delete()
    session.flush()
    return request_status.Status.ok()


def like(session: Session, comment_id: int, username: str) -> request_status.Status:
    """Ставит лайк username на комментарий, заодно снимая его дизлайк. Идемпотентно
    (это PUT): повторный вызов ничего не меняет.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: кто ставит лайк.

    Returns:
        `Status`:
            - OK — лайк стоит.
            - NotFound — комментарий не найден.
            - Forbidden — username является его автором.
    """
    return _set_reaction(session, comment_id, username, ReactionType.LIKE)


def dislike(session: Session, comment_id: int, username: str) -> request_status.Status:
    """Ставит дизлайк username на комментарий, заодно снимая его лайк. Идемпотентно
    (это PUT): повторный вызов ничего не меняет.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: кто ставит дизлайк.

    Returns:
        `Status`:
            - OK — дизлайк стоит.
            - NotFound — комментарий не найден.
            - Forbidden — username является его автором.
    """
    return _set_reaction(session, comment_id, username, ReactionType.DISLIKE)


def remove_like(
    session: Session, comment_id: int, username: str
) -> request_status.Status:
    """Снимает лайк username с комментария. Идемпотентно (это DELETE): если лайка
    нет, это не ошибка. Проверка авторства не нужна: автор не может поставить
    лайк, значит снимать ему нечего.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: чей лайк снимается.

    Returns:
        `Status`:
            - OK — лайка больше нет.
            - NotFound — комментарий не найден.
    """
    return _remove_reaction(session, comment_id, username, ReactionType.LIKE)


def remove_dislike(
    session: Session, comment_id: int, username: str
) -> request_status.Status:
    """Снимает дизлайк username с комментария. Идемпотентно (это DELETE): если
    дизлайка нет, это не ошибка.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: чей дизлайк снимается.

    Returns:
        `Status`:
            - OK — дизлайка больше нет.
            - NotFound — комментарий не найден.
    """
    return _remove_reaction(session, comment_id, username, ReactionType.DISLIKE)


_CommentRow = Row[str, int, int | None, str, bool, int]

# Поддерживаемые режимы сортировки дерева комментариев в `GET /articles/{id}`
# (см. decisions/0016-comments-inline-and-author-bans.md и REQ-CMT-004).
CommentSort = Literal["rating", "newest"]
DEFAULT_COMMENT_SORT: CommentSort = "rating"
_VALID_COMMENT_SORTS: frozenset[str] = frozenset({"rating", "newest"})


def answers(
    id: int | None,
    comments: list[_CommentRow],
    likes_by_id: Mapping[int, int] | None = None,
    dislikes_by_id: Mapping[int, int] | None = None,
    liked_ids: AbstractSet[int] | None = None,
    disliked_ids: AbstractSet[int] | None = None,
    authors_by_username: Mapping[str, dict[str, object]] | None = None,
    sort_mode: CommentSort = DEFAULT_COMMENT_SORT,
) -> list[dict[str, object]]:
    """Итеративно за O(N log N) строит и сортирует дерево ответов на id
    (при любом порядке входных строк).

    Неудалённый узел включает превью автора (`author_preview`), текст, дату
    создания, счётчики реакций и флаги реакций вызывающего. Удалённый узел
    отдаётся только заглушкой без этих полей (см. decisions/0005-soft-delete.md).

    Правила сортировки едины для каждого уровня дерева (корней и всех вложенных
    `answers`, включая детей удалённых заглушек):
    - `"rating"` (по умолчанию): `(rating DESC, creation_date DESC, id DESC)`;
      мягко удалённая заглушка получает эффективный рейтинг `0`, чтобы её
      позиция не раскрывала прежние реакции до удаления;
    - `"newest"`: `(creation_date DESC, id DESC)`; свежие ответы не поднимают
      старую корневую ветку, так как каждый узел сортируется по собственному
      `creation_date`.

    Предварительная сортировка плоского списка строк гарантирует нужный порядок
    в каждом списке `children_by_parent[parent_id]` без рекурсии и без чтения
    отсутствующего `creation_date` из словаря удалённой заглушки.

    Экстремальная глубина (5000+ уровней) осознанно не ограничивается на этапе
    прототипа: на сервере сборка, сортировка и сериализация итеративны, риск
    остаётся на клиенте.

    Args:
        id: id родительского комментария (или None для верхнего уровня).
        comments: плоский список всех комментариев статьи.
        likes_by_id: карта `{comment_id: likes}` для неудалённых комментариев.
        dislikes_by_id: карта `{comment_id: dislikes}` для неудалённых комментариев.
        liked_ids: множество id комментариев, лайкнутых вызывающим.
        disliked_ids: множество id комментариев, дизлайкнутых вызывающим.
        authors_by_username: карта `{username_lower: author_preview}` для авторов
            неудалённых комментариев.
        sort_mode: режим сортировки дерева (`"rating"` или `"newest"`).

    Returns:
        Отсортированное дерево ответов (list[dict]).
    """
    if sort_mode not in _VALID_COMMENT_SORTS:
        raise ValueError(f"Unsupported comment sort mode: {sort_mode!r}")

    def _sort_key(item: _CommentRow) -> tuple[int, int, int]:
        if sort_mode == "rating" and not item.is_deleted:
            likes_val = likes_by_id.get(item.id, 0) if likes_by_id is not None else 0
            dislikes_val = (
                dislikes_by_id.get(item.id, 0) if dislikes_by_id is not None else 0
            )
            rating_val = likes_val - dislikes_val
        else:
            # В режиме `rating` мягко удалённая заглушка получает нейтральный
            # рейтинг 0 (старые реакции не учитываются и не раскрываются);
            # в режиме `newest` сравнение идёт строго по (creation_date, id).
            rating_val = 0
        return (rating_val, item.creation_date, item.id)

    children_by_parent: dict[int | None, list[dict[str, object]]] = {}
    for item in sorted(comments, key=_sort_key, reverse=True):
        children = children_by_parent.setdefault(item.id, [])
        node: dict[str, object] = {
            "id": item.id,
            # -1 наружу для комментария верхнего уровня — см. scheme.Comment.parent_id.
            "parent_id": -1 if item.parent_id is None else item.parent_id,
            "is_deleted": item.is_deleted,
            "answers": children,
        }
        if not item.is_deleted:
            likes_val = likes_by_id.get(item.id, 0) if likes_by_id is not None else 0
            dislikes_val = (
                dislikes_by_id.get(item.id, 0) if dislikes_by_id is not None else 0
            )
            author_key = item.author_username.lower()
            node["author_preview"] = (
                authors_by_username[author_key]
                if authors_by_username is not None and author_key in authors_by_username
                else {"is_deleted": True}
            )
            node["text"] = item.text
            node["creation_date"] = item.creation_date
            node["likes"] = likes_val
            node["dislikes"] = dislikes_val
            node["rating"] = likes_val - dislikes_val
            node["is_liked"] = liked_ids is not None and item.id in liked_ids
            node["is_disliked"] = disliked_ids is not None and item.id in disliked_ids
        children_by_parent.setdefault(item.parent_id, []).append(node)
    return children_by_parent.get(id, [])


@overload
def from_article(
    session: Session,
    article_id: int,
    username: str | None = None,
    check_exists: Literal[True] = True,
    comments_sort: CommentSort = DEFAULT_COMMENT_SORT,
) -> tuple[request_status.Status, list[dict[str, object]] | None]: ...


@overload
def from_article(
    session: Session,
    article_id: int,
    username: str | None = None,
    *,
    check_exists: Literal[False],
    comments_sort: CommentSort = DEFAULT_COMMENT_SORT,
) -> tuple[request_status.Status, list[dict[str, object]]]: ...


def from_article(
    session: Session,
    article_id: int,
    username: str | None = None,
    check_exists: bool = True,
    comments_sort: CommentSort = DEFAULT_COMMENT_SORT,
) -> tuple[request_status.Status, list[dict[str, object]] | None]:
    """Строит и сортирует дерево комментариев статьи за O(1) SQL-запросов.

    Авторы активных комментариев загружаются пакетно по уже полученным
    `author_username` без повторного JOIN к `comments`. Счётчики и флаги реакций
    собираются пакетно через JOIN с `comments` (размер SQL не зависит от числа
    комментариев). Если у статьи нет неудалённых комментариев, таблицы `users` и
    реакций не опрашиваются, но сортировка заглушек всё равно применяется.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: имя пользователя для расчёта `is_liked`/`is_disliked`
            или `None` для гостя (см. decisions/0008-anonymous-user.md).
        check_exists: проверять ли существование и `is_deleted=False` у статьи.
            Из `backend.get_article` передаётся `False`, так как `article.get`
            уже проверил статью в начале транзакции.
        comments_sort: режим сортировки дерева (`"rating"` или `"newest"`).

    Returns:
        Кортеж (`Status`, list[dict] | None):
            - OK и отсортированный список корней дерева — при успехе.
            - NotFound и `None` — если статья не найдена или удалена.
    """
    if comments_sort not in _VALID_COMMENT_SORTS:
        raise ValueError(f"Unsupported comment sort mode: {comments_sort!r}")

    if check_exists:
        # Проверяем существование статьи напрямую через scheme.Article, чтобы
        # не вводить циклический импорт между db/comment.py и db/article.py.
        article_exists = (
            session.query(scheme.Article.id)
            .where(
                scheme.Article.id == article_id,
                scheme.Article.is_deleted.is_(False),
            )
            .scalar()
        )
        if article_exists is None:
            return request_status.not_found("article with id", article_id), None

    comments = (
        session.query(
            scheme.Comment.author_username,
            scheme.Comment.id,
            scheme.Comment.parent_id,
            scheme.Comment.text,
            scheme.Comment.is_deleted,
            scheme.Comment.creation_date,
        )
        .where(scheme.Comment.article_id == article_id)
        .order_by(scheme.Comment.creation_date.asc(), scheme.Comment.id.asc())
        .all()
    )
    active_author_usernames = sorted(
        {row.author_username.lower() for row in comments if not row.is_deleted}
    )
    if not active_author_usernames:
        return request_status.Status.ok(), answers(
            None, comments, sort_mode=comments_sort
        )

    # Загружаем уникальных авторов активных комментариев пакетным SELECT по уже
    # полученным author_username (O(1) SQL-запросов): это не дублирует
    # avatar/description по строкам комментариев, сохраняет индексную сортировку
    # основного SELECT FROM comments по ix_comments_article_id_creation_date_id
    # без Using temporary / Using filesort в MySQL 8 и не перечитывает comments
    # повторным JOIN — при удалении единственного комментария автора между
    # выборками под READ COMMITTED активный аккаунт не получит ложный is_deleted.
    authors_by_username: dict[str, dict[str, object]] = {
        row.username.lower(): user.author_preview(
            username=row.username,
            nickname=row.nickname,
            avatar=row.avatar,
            description=row.description,
            is_deleted=row.is_deleted,
        )
        for row in (
            session.query(
                scheme.User.username,
                scheme.User.nickname,
                scheme.User.avatar,
                scheme.User.description,
                scheme.User.is_deleted,
            )
            .where(scheme.User.username.in_(active_author_usernames))
            .all()
        )
    }

    # Считаем лайки и дизлайки всех активных комментариев статьи одним SELECT
    # по comment_reactions: единый MVCC-снимок под READ COMMITTED исключает
    # рассинхронизацию likes/dislikes при параллельном переключении реакции, а
    # классификация через SQL CASE гарантирует совпадение с одиночными агрегатами.
    likes_by_id: dict[int, int] = {}
    dislikes_by_id: dict[int, int] = {}
    for comment_id, likes_cnt, dislikes_cnt in (
        session.query(
            scheme.CommentReaction.comment_id,
            func.count(
                case(
                    (
                        scheme.CommentReaction.reaction_type == ReactionType.LIKE.value,
                        1,
                    )
                )
            ),
            func.count(
                case(
                    (
                        scheme.CommentReaction.reaction_type
                        == ReactionType.DISLIKE.value,
                        1,
                    )
                )
            ),
        )
        .join(scheme.Comment, scheme.CommentReaction.comment_id == scheme.Comment.id)
        .where(
            scheme.Comment.article_id == article_id,
            scheme.Comment.is_deleted.is_(False),
        )
        .group_by(scheme.CommentReaction.comment_id)
        .all()
    ):
        likes_by_id[int(comment_id)] = int(likes_cnt)
        dislikes_by_id[int(comment_id)] = int(dislikes_cnt)

    liked_ids: set[int] = set()
    disliked_ids: set[int] = set()
    if username is not None:
        normalized_user = username.lower()
        for comment_id, is_liked_flag, is_disliked_flag in (
            session.query(
                scheme.CommentReaction.comment_id,
                scheme.CommentReaction.reaction_type == ReactionType.LIKE.value,
                scheme.CommentReaction.reaction_type == ReactionType.DISLIKE.value,
            )
            .join(
                scheme.Comment, scheme.CommentReaction.comment_id == scheme.Comment.id
            )
            .where(
                scheme.Comment.article_id == article_id,
                scheme.Comment.is_deleted.is_(False),
                scheme.CommentReaction.username == normalized_user,
            )
            .all()
        ):
            if bool(is_liked_flag):
                liked_ids.add(int(comment_id))
            elif bool(is_disliked_flag):
                disliked_ids.add(int(comment_id))

    return request_status.Status.ok(), answers(
        None,
        comments,
        likes_by_id,
        dislikes_by_id,
        liked_ids,
        disliked_ids,
        authors_by_username,
        sort_mode=comments_sort,
    )


def get(
    session: Session, comment_id: int, username: str | None = None
) -> tuple[request_status.Status, dict[str, object] | None]:
    """Возвращает полный ресурс комментария или структурную заглушку удалённого.

    По симметрии с деревом комментариев (`get_tree`) и решением
    `decisions/0029-comment-resource-get-contract.md`:
    - для активного комментария возвращаются метаданные, `author_preview`
      (с учётом мягкого удаления аккаунта автора), текст, дата и согласованные
      счётчики/флаги реакций без поддерева `answers`;
    - для мягко удалённого комментария при живой статье возвращается
      обезличенная заглушка `{id, article_id, parent_id, is_deleted: True}`;
    - для несуществующего комментария и комментария удалённой статьи — `NotFound`.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: имя пользователя для расчёта `is_liked`/`is_disliked`
            или `None` для гостя (см. decisions/0008-anonymous-user.md).

    Returns:
        Кортеж (`Status`, dict | None):
            - OK и словарь с полями комментария (или заглушкой) — при успехе.
            - NotFound и `None` — если комментарий не найден или удалена его статья.
    """
    row = (
        session.query(
            scheme.Comment.id,
            scheme.Comment.article_id,
            scheme.Comment.parent_id,
            scheme.Comment.text,
            scheme.Comment.is_deleted,
            scheme.Comment.creation_date,
            scheme.User.username,
            scheme.User.nickname,
            scheme.User.avatar,
            scheme.User.description,
            scheme.User.is_deleted.label("author_is_deleted"),
        )
        .join(scheme.Article, scheme.Comment.article_id == scheme.Article.id)
        .join(scheme.User, scheme.Comment.author_username == scheme.User.username)
        .where(
            scheme.Comment.id == comment_id,
            scheme.Article.is_deleted.is_(False),
        )
        .one_or_none()
    )
    if row is None:
        return request_status.not_found("comment with id", comment_id), None

    parent_id = -1 if row.parent_id is None else row.parent_id
    if row.is_deleted:
        return request_status.Status.ok(), {
            "id": row.id,
            "article_id": row.article_id,
            "parent_id": parent_id,
            "is_deleted": True,
        }

    likes_val, dislikes_val = _count_reactions(session, comment_id)
    _, (is_liked_val, is_disliked_val) = user_reaction(
        session, comment_id, username, check_exists=False
    )

    return request_status.Status.ok(), {
        "id": row.id,
        "article_id": row.article_id,
        "parent_id": parent_id,
        "is_deleted": False,
        "author_preview": user.author_preview(
            username=row.username,
            nickname=row.nickname,
            avatar=row.avatar,
            description=row.description,
            is_deleted=row.author_is_deleted,
        ),
        "text": row.text,
        "creation_date": row.creation_date,
        "likes": likes_val,
        "dislikes": dislikes_val,
        "rating": likes_val - dislikes_val,
        "is_liked": is_liked_val,
        "is_disliked": is_disliked_val,
    }


def _count_likes(session: Session, comment_id: int) -> int:
    """Считает лайки комментария без проверки существования (для внутреннего вызова).

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.

    Returns:
        Количество лайков.
    """
    return (
        session.query(scheme.CommentReaction)
        .where(
            scheme.CommentReaction.comment_id == comment_id,
            scheme.CommentReaction.reaction_type == ReactionType.LIKE.value,
        )
        .count()
    )


def _count_dislikes(session: Session, comment_id: int) -> int:
    """Считает дизлайки комментария без проверки существования (для внутреннего вызова).

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.

    Returns:
        Количество дизлайков.
    """
    return (
        session.query(scheme.CommentReaction)
        .where(
            scheme.CommentReaction.comment_id == comment_id,
            scheme.CommentReaction.reaction_type == ReactionType.DISLIKE.value,
        )
        .count()
    )


def _count_reactions(session: Session, comment_id: int) -> tuple[int, int]:
    """Считает лайки и дизлайки комментария одним SQL-запросом (внутренний вызов).

    Условный COUNT по единой таблице `comment_reactions` выполняется за один
    проход в едином MVCC-снимке даже под READ COMMITTED, поэтому likes, dislikes
    и вычисляемый из них rating не могут разойтись при параллельном переключении
    реакции.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.

    Returns:
        Кортеж `(likes, dislikes)`.
    """
    row = session.execute(
        select(
            func.count(
                case(
                    (
                        scheme.CommentReaction.reaction_type == ReactionType.LIKE.value,
                        1,
                    )
                )
            ),
            func.count(
                case(
                    (
                        scheme.CommentReaction.reaction_type
                        == ReactionType.DISLIKE.value,
                        1,
                    )
                )
            ),
        ).where(scheme.CommentReaction.comment_id == comment_id)
    ).one()
    return int(row[0]), int(row[1])


@overload
def likes_count(
    session: Session, comment_id: int, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, int | None]: ...


@overload
def likes_count(
    session: Session, comment_id: int, *, check_exists: Literal[False]
) -> tuple[request_status.Status, int]: ...


def likes_count(
    session: Session, comment_id: int, *, check_exists: bool = True
) -> tuple[request_status.Status, int | None]:
    """Считает количество лайков комментария.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        check_exists: проверять ли существование комментария.

    Returns:
        Кортеж (`Status`, int):
            - OK и количество лайков — если комментарий найден.
            - NotFound и `None` — если комментарий не найден.
    """
    if check_exists and is_comment_not_exist(session, comment_id):
        return request_status.not_found("comment with id", comment_id), None
    return request_status.Status.ok(), _count_likes(session, comment_id)


@overload
def dislikes_count(
    session: Session, comment_id: int, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, int | None]: ...


@overload
def dislikes_count(
    session: Session, comment_id: int, *, check_exists: Literal[False]
) -> tuple[request_status.Status, int]: ...


def dislikes_count(
    session: Session, comment_id: int, *, check_exists: bool = True
) -> tuple[request_status.Status, int | None]:
    """Считает количество дизлайков комментария.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        check_exists: проверять ли существование комментария.

    Returns:
        Кортеж (`Status`, int):
            - OK и количество дизлайков — если комментарий найден.
            - NotFound и `None` — если комментарий не найден.
    """
    if check_exists and is_comment_not_exist(session, comment_id):
        return request_status.not_found("comment with id", comment_id), None
    return request_status.Status.ok(), _count_dislikes(session, comment_id)


@overload
def reaction_counts(
    session: Session, comment_id: int, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, tuple[int, int] | None]: ...


@overload
def reaction_counts(
    session: Session, comment_id: int, *, check_exists: Literal[False]
) -> tuple[request_status.Status, tuple[int, int]]: ...


def reaction_counts(
    session: Session, comment_id: int, *, check_exists: bool = True
) -> tuple[request_status.Status, tuple[int, int] | None]:
    """Возвращает согласованную пару `(likes, dislikes)` комментария за один SQL-запрос.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        check_exists: проверять ли существование комментария.

    Returns:
        Кортеж (`Status`, `(likes, dislikes)`):
            - OK и `(likes, dislikes)` — если комментарий найден.
            - NotFound и `None` — если комментарий не найден.
    """
    if check_exists and is_comment_not_exist(session, comment_id):
        return request_status.not_found("comment with id", comment_id), None
    return request_status.Status.ok(), _count_reactions(session, comment_id)


def is_liked(
    session: Session,
    comment_id: int,
    username: str | None,
    *,
    check_exists: bool = True,
) -> tuple[request_status.Status, bool]:
    """Проверяет, лайкнул ли username комментарий.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: имя пользователя.
        check_exists: проверять ли существование комментария (можно отключить,
            если вызывающий уже проверил его в текущей транзакции).

    Returns:
        Кортеж (`Status`, bool):
            - OK и `True`/`False` — лайкнул ли username комментарий.
            - OK и `False` — если комментарий не существует.
    """
    if username is None or (check_exists and is_comment_not_exist(session, comment_id)):
        return request_status.Status.ok(), False
    username = username.lower()
    return (
        request_status.Status.ok(),
        session.query(scheme.CommentReaction.comment_id)
        .where(
            scheme.CommentReaction.comment_id == comment_id,
            scheme.CommentReaction.username == username,
            scheme.CommentReaction.reaction_type == ReactionType.LIKE.value,
        )
        .scalar()
        is not None,
    )


def is_disliked(
    session: Session,
    comment_id: int,
    username: str | None,
    *,
    check_exists: bool = True,
) -> tuple[request_status.Status, bool]:
    """Проверяет, дизлайкнул ли username комментарий.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: имя пользователя.
        check_exists: проверять ли существование комментария (можно отключить,
            если вызывающий уже проверил его в текущей транзакции).

    Returns:
        Кортеж (`Status`, bool):
            - OK и `True`/`False` — дизлайкнул ли username комментарий.
            - OK и `False` — если комментарий не существует.
    """
    if username is None or (check_exists and is_comment_not_exist(session, comment_id)):
        return request_status.Status.ok(), False
    username = username.lower()
    return (
        request_status.Status.ok(),
        session.query(scheme.CommentReaction.comment_id)
        .where(
            scheme.CommentReaction.comment_id == comment_id,
            scheme.CommentReaction.username == username,
            scheme.CommentReaction.reaction_type == ReactionType.DISLIKE.value,
        )
        .scalar()
        is not None,
    )


def user_reaction(
    session: Session,
    comment_id: int,
    username: str | None,
    *,
    check_exists: bool = True,
) -> tuple[request_status.Status, tuple[bool, bool]]:
    """Возвращает согласованную пару `(is_liked, is_disliked)` комментария за один
    SQL-запрос.

    Одиночный SELECT по составному первичному ключу `(comment_id, username)`
    выполняется в едином MVCC-снимке под READ COMMITTED, поэтому параллельное
    переключение реакции не может дать `(True, True)`. Для гостя
    (`username=None`) запрос к БД не выполняется.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: имя пользователя или `None` для гостя.
        check_exists: проверять ли существование комментария (можно отключить,
            если вызывающий уже проверил его в текущей транзакции).

    Returns:
        Кортеж (`Status`, `(is_liked, is_disliked)`):
            - OK и `(is_liked, is_disliked)` — флаги реакции пользователя.
            - OK и `(False, False)` — для гостя или несуществующего комментария.
    """
    if username is None or (check_exists and is_comment_not_exist(session, comment_id)):
        return request_status.Status.ok(), (False, False)
    # Сравнение с ReactionType выполняется в SQL по collation колонки, чтобы
    # одиночное чтение всегда совпадало с SQL-агрегатами (в том числе на
    # унаследованной CI-схеме до её обновления).
    row = (
        session.query(
            scheme.CommentReaction.reaction_type == ReactionType.LIKE.value,
            scheme.CommentReaction.reaction_type == ReactionType.DISLIKE.value,
        )
        .where(
            scheme.CommentReaction.comment_id == comment_id,
            scheme.CommentReaction.username == username.lower(),
        )
        .first()
    )
    if row is None:
        return request_status.Status.ok(), (False, False)
    return request_status.Status.ok(), (bool(row[0]), bool(row[1]))
