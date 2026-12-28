"""
Этот файл служит для хранения логики работы со статьями: публикация, лайки/дизлайки,
теги, превью и построение отфильтрованной/отсортированной ленты (`feed_get`).
"""

from . import article_feed, scheme, user
from .rows import is_duplicate_entry_error
from .scheme.base import ReactionType
from .. import request_status
from collections.abc import Mapping, Sequence
import json
import time
from typing import Literal, NewType, overload
from sqlalchemy import case, false, func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

# Уже провалидированная и сериализованная JSON-строка (ensure_ascii=False,
# allow_nan=False). NewType не даёт случайно передать обычную строку вроде title
# вместо JSON-поля и позволяет переиспользовать результат валидации без
# повторного json.dumps на границе БД.
SerializedJson = NewType("SerializedJson", str)

_JsonMap = Mapping[str, object]
_BodyBlocks = Sequence[Mapping[str, object]]
_FilterMap = Mapping[str, Sequence[str]]
_StatusInt = tuple[request_status.Status, int | None]


def is_article_not_exist(session: Session, article_id: int) -> bool:
    """Проверяет, существует ли статья с указанным id. Удалённая статья считается
    несуществующей (см. decisions/0005-soft-delete.md).

    Граница применения: использовать только когда сама строка `articles` не
    нужна, а операция идёт с другой (дочерней/связующей) таблицей (например,
    `remove_like`, `remove_dislike`, `likes_count`, `tags`, `backend.add_comment`).
    Если функция и так читает или изменяет строку/колонку `articles`, нужно делать
    одиночный `SELECT ... WHERE is_deleted IS FALSE` и проверять `row is None`.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.

    Returns:
        `True`, если статьи не существует или она удалена, иначе `False`.
    """
    article_id_row = (
        session.query(scheme.Article.id)
        .where(scheme.Article.id == article_id, scheme.Article.is_deleted.is_(False))
        .scalar()
    )
    return article_id_row is None


def post(
    session: Session,
    title: str,
    body: _BodyBlocks | SerializedJson,
    author: str,
    article_preview: _JsonMap | SerializedJson,
) -> int:
    """Создает статью с предсобранным сервером превью.

    Args:
        session: сессия SQLAlchemy.
        title: заголовок статьи.
        body: структурированное тело статьи (список блоков для сериализации в
            JSON-массив или уже готовый `SerializedJson` с границы API).
        author: username автора.
        article_preview: собранное сервером превью (`{"text", "image"}` или уже
            готовый `SerializedJson`).

    Returns:
        id созданной статьи.
    """
    author = author.lower()
    # ensure_ascii=False: иначе каждая русская буква хранилась бы как \uXXXX и
    # занимала 6 байт вместо 2. allow_nan=False: запрещаем невалидный для
    # JSON.parse() в браузерах NaN/Infinity на уровне сериализации в БД.
    body_json = (
        body
        if isinstance(body, str)
        else json.dumps(body, ensure_ascii=False, allow_nan=False)
    )
    preview_json = (
        article_preview
        if isinstance(article_preview, str)
        else json.dumps(article_preview, ensure_ascii=False, allow_nan=False)
    )
    article = scheme.Article(
        title=title,
        body=body_json,
        article_preview=preview_json,
        author_username=author,
        creation_date=round(time.time() * 1000),
    )
    session.add(article)
    session.flush()
    return article.id


def delete(session: Session, article_id: int, username: str) -> request_status.Status:
    """Мягко удаляет статью. Идемпотентно (это DELETE): автор может повторить вызов.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: кто удаляет.

    Returns:
        `Status`:
            - OK — статья удалена.
            - NotFound — статьи нет, либо она удалена и вызывающий не её автор:
              посторонний не должен узнать, что такая статья была.
            - Forbidden — статья не удалена и вызывающий не её автор.
    """
    username = username.lower()
    # Читаем только (author_username, is_deleted), не выгружая articles.body
    # (MEDIUMTEXT до 16 МБ).
    row = (
        session.query(scheme.Article.author_username, scheme.Article.is_deleted)
        .where(scheme.Article.id == article_id)
        .one_or_none()
    )
    author_username, is_deleted = row if row is not None else (None, False)
    is_author = author_username is not None and author_username.lower() == username
    if row is None or (is_deleted and not is_author):
        return request_status.not_found("article with id", article_id)
    if not is_author:
        return request_status.Status.error(
            request_status.ErrorType.Forbidden,
            "User cannot delete someone else's article",
        )
    if not is_deleted:
        session.query(scheme.Article).where(scheme.Article.id == article_id).update(
            {scheme.Article.is_deleted: True}
        )
        session.flush()
    return request_status.Status.ok()


def add_tags(
    session: Session, tags: list[str], article_id: int
) -> request_status.Status:
    """Создает по строке в article_tags для каждого тега из tags.

    Дубликаты ловятся по первичному ключу (MySQL-код 1062 ER_DUP_ENTRY), а не
    сравнением в Python: одинаковость тегов определяет правило сравнения колонки в БД
    (например, без учёта регистра), и повторять его в коде значило бы рано или поздно
    разойтись с ним. Прочие IntegrityError (например, нарушение FOREIGN KEY 1452)
    пробрасываются наверх, чтобы не маскироваться под дубликат тега.

    Args:
        session: сессия SQLAlchemy.
        tags: список тегов.
        article_id: id статьи, которой принадлежат теги.

    Returns:
        `Status`:
            - OK — теги созданы.
            - InvalidParameters — в tags есть одинаковые теги. Откат транзакции,
              в том числе самой статьи, делает API-метод.
    """
    session.add_all(
        scheme.ArticleTag(tag_name=tag, article_id=article_id) for tag in tags
    )
    try:
        session.flush()
    except IntegrityError as exc:
        if not is_duplicate_entry_error(exc):
            raise
        return request_status.Status.error(
            request_status.ErrorType.InvalidParameters,
            "Article tags must be unique",
            errors=[{"pointer": "/tags", "detail": "must not contain duplicates"}],
        )
    return request_status.Status.ok()


def is_liked(
    session: Session,
    article_id: int,
    username: str | None,
    *,
    check_exists: bool = True,
) -> tuple[request_status.Status, bool]:
    """Проверяет, лайкнул ли username статью.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: имя пользователя.
        check_exists: проверять ли существование статьи (можно отключить,
            если вызывающий уже проверил её в текущей транзакции).

    Returns:
        Кортеж (`Status`, bool):
            - OK и `True`/`False` — лайкнул ли username статью.
            - OK и `False` — если статья не существует.
    """
    if username is None or (check_exists and is_article_not_exist(session, article_id)):
        return request_status.Status.ok(), False
    username = username.lower()
    return (
        request_status.Status.ok(),
        session.query(scheme.ArticleReaction.article_id)
        .where(
            scheme.ArticleReaction.article_id == article_id,
            scheme.ArticleReaction.username == username,
            scheme.ArticleReaction.reaction_type == ReactionType.LIKE.value,
        )
        .scalar()
        is not None,
    )


def is_disliked(
    session: Session,
    article_id: int,
    username: str | None,
    *,
    check_exists: bool = True,
) -> tuple[request_status.Status, bool]:
    """Проверяет, дизлайкнул ли username статью.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: имя пользователя.
        check_exists: проверять ли существование статьи (можно отключить,
            если вызывающий уже проверил её в текущей транзакции).

    Returns:
        Кортеж (`Status`, bool):
            - OK и `True`/`False` — дизлайкнул ли username статью.
            - OK и `False` — если статья не существует.
    """
    if username is None or (check_exists and is_article_not_exist(session, article_id)):
        return request_status.Status.ok(), False
    username = username.lower()
    return (
        request_status.Status.ok(),
        session.query(scheme.ArticleReaction.article_id)
        .where(
            scheme.ArticleReaction.article_id == article_id,
            scheme.ArticleReaction.username == username,
            scheme.ArticleReaction.reaction_type == ReactionType.DISLIKE.value,
        )
        .scalar()
        is not None,
    )


def user_reaction(
    session: Session,
    article_id: int,
    username: str | None,
    *,
    check_exists: bool = True,
) -> tuple[request_status.Status, tuple[bool, bool]]:
    """Возвращает согласованную пару `(is_liked, is_disliked)` статьи за один
    SQL-запрос.

    Одиночный SELECT по составному первичному ключу `(article_id, username)`
    выполняется в едином MVCC-снимке под READ COMMITTED, поэтому параллельное
    переключение реакции не может дать `(True, True)`. Для гостя
    (`username=None`) запрос к БД не выполняется.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: имя пользователя или `None` для гостя.
        check_exists: проверять ли существование статьи (можно отключить,
            если вызывающий уже проверил её в текущей транзакции).

    Returns:
        Кортеж (`Status`, `(is_liked, is_disliked)`):
            - OK и `(is_liked, is_disliked)` — флаги реакции пользователя.
            - OK и `(False, False)` — для гостя или несуществующей статьи.
    """
    if username is None or (check_exists and is_article_not_exist(session, article_id)):
        return request_status.Status.ok(), (False, False)
    # Сравнение с ReactionType выполняется в SQL по collation колонки, чтобы
    # одиночное чтение всегда совпадало с SQL-агрегатами (в том числе на
    # унаследованной CI-схеме до её обновления).
    row = (
        session.query(
            scheme.ArticleReaction.reaction_type == ReactionType.LIKE.value,
            scheme.ArticleReaction.reaction_type == ReactionType.DISLIKE.value,
        )
        .where(
            scheme.ArticleReaction.article_id == article_id,
            scheme.ArticleReaction.username == username.lower(),
        )
        .first()
    )
    if row is None:
        return request_status.Status.ok(), (False, False)
    return request_status.Status.ok(), (bool(row[0]), bool(row[1]))


def _count_likes(session: Session, article_id: int) -> int:
    """Считает лайки статьи без проверки существования (для внутреннего вызова).

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.

    Returns:
        Количество лайков.
    """
    return (
        session.query(scheme.ArticleReaction)
        .where(
            scheme.ArticleReaction.article_id == article_id,
            scheme.ArticleReaction.reaction_type == ReactionType.LIKE.value,
        )
        .count()
    )


def _count_dislikes(session: Session, article_id: int) -> int:
    """Считает дизлайки статьи без проверки существования (для внутреннего вызова).

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.

    Returns:
        Количество дизлайков.
    """
    return (
        session.query(scheme.ArticleReaction)
        .where(
            scheme.ArticleReaction.article_id == article_id,
            scheme.ArticleReaction.reaction_type == ReactionType.DISLIKE.value,
        )
        .count()
    )


@overload
def likes_count(
    session: Session, article_id: int, *, check_exists: Literal[True] = True
) -> _StatusInt: ...


@overload
def likes_count(
    session: Session, article_id: int, *, check_exists: Literal[False]
) -> tuple[request_status.Status, int]: ...


def likes_count(
    session: Session, article_id: int, *, check_exists: bool = True
) -> _StatusInt:
    """Считает количество лайков статьи.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        check_exists: проверять ли существование статьи.

    Returns:
        Кортеж (`Status`, int):
            - OK и количество лайков — если статья найдена.
            - NotFound и `None` — если статья не найдена.
    """
    if check_exists and is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id), None
    return request_status.Status.ok(), _count_likes(session, article_id)


@overload
def dislikes_count(
    session: Session, article_id: int, *, check_exists: Literal[True] = True
) -> _StatusInt: ...


@overload
def dislikes_count(
    session: Session, article_id: int, *, check_exists: Literal[False]
) -> tuple[request_status.Status, int]: ...


def dislikes_count(
    session: Session, article_id: int, *, check_exists: bool = True
) -> _StatusInt:
    """Считает количество дизлайков статьи.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        check_exists: проверять ли существование статьи.

    Returns:
        Кортеж (`Status`, int):
            - OK и количество дизлайков — если статья найдена.
            - NotFound и `None` — если статья не найдена.
    """
    if check_exists and is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id), None
    return request_status.Status.ok(), _count_dislikes(session, article_id)


def _count_reactions(session: Session, article_id: int) -> tuple[int, int]:
    """Считает лайки и дизлайки статьи одним SQL-запросом без проверки существования.

    Условный COUNT по единой таблице `article_reactions` выполняется за один
    проход в едином MVCC-снимке даже под READ COMMITTED, поэтому likes, dislikes
    и вычисляемый из них rating не могут разойтись при параллельном переключении
    реакции.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.

    Returns:
        Кортеж `(likes, dislikes)`.
    """
    row = session.execute(
        select(
            func.count(
                case(
                    (
                        scheme.ArticleReaction.reaction_type == ReactionType.LIKE.value,
                        1,
                    )
                )
            ),
            func.count(
                case(
                    (
                        scheme.ArticleReaction.reaction_type
                        == ReactionType.DISLIKE.value,
                        1,
                    )
                )
            ),
        ).where(scheme.ArticleReaction.article_id == article_id)
    ).one()
    return int(row[0]), int(row[1])


@overload
def reaction_counts(
    session: Session, article_id: int, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, tuple[int, int] | None]: ...


@overload
def reaction_counts(
    session: Session, article_id: int, *, check_exists: Literal[False]
) -> tuple[request_status.Status, tuple[int, int]]: ...


def reaction_counts(
    session: Session, article_id: int, *, check_exists: bool = True
) -> tuple[request_status.Status, tuple[int, int] | None]:
    """Возвращает согласованную пару `(likes, dislikes)` статьи за один SQL-запрос.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        check_exists: проверять ли существование статьи.

    Returns:
        Кортеж (`Status`, `(likes, dislikes)`):
            - OK и `(likes, dislikes)` — если статья найдена.
            - NotFound и `None` — если статья не найдена.
    """
    if check_exists and is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id), None
    return request_status.Status.ok(), _count_reactions(session, article_id)


@overload
def comments_count(
    session: Session, article_id: int, *, check_exists: Literal[True] = True
) -> _StatusInt: ...


@overload
def comments_count(
    session: Session, article_id: int, *, check_exists: Literal[False]
) -> tuple[request_status.Status, int]: ...


def comments_count(
    session: Session, article_id: int, *, check_exists: bool = True
) -> _StatusInt:
    """Считает количество комментариев статьи, не считая удалённые: заглушка
    нужна только для сохранения ветки ответов.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        check_exists: проверять ли существование статьи.

    Returns:
        Кортеж (`Status`, int):
            - OK и количество комментариев — если статья найдена.
            - NotFound и `None` — если статья не найдена.
    """
    if check_exists and is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id), None
    comments_count = (
        session.query(scheme.Comment)
        .where(
            scheme.Comment.article_id == article_id,
            scheme.Comment.is_deleted.is_(False),
        )
        .count()
    )
    return request_status.Status.ok(), comments_count


def creation_date(session: Session, article_id: int) -> _StatusInt:
    """Возвращает дату создания статьи без загрузки `Article.body`.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.

    Returns:
        Кортеж (`Status`, int):
            - OK и дата создания (мс с 1970 года) — если статья найдена.
            - NotFound и `None` — если статья не найдена или удалена.
    """
    value = (
        session.query(scheme.Article.creation_date)
        .where(scheme.Article.id == article_id, scheme.Article.is_deleted.is_(False))
        .scalar()
    )
    if value is None:
        return request_status.not_found("article with id", article_id), None
    return request_status.Status.ok(), value


def get(
    session: Session, article_id: int
) -> tuple[request_status.Status, scheme.Article | None]:
    """Возвращает ORM-объект статьи за один запрос.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.

    Returns:
        Кортеж (`Status`, Article):
            - OK и объект статьи — если статья найдена.
            - NotFound и `None` — если статья не найдена.
    """
    article = (
        session.query(scheme.Article)
        .where(scheme.Article.id == article_id, scheme.Article.is_deleted.is_(False))
        .scalar()
    )
    if article is None:
        return request_status.not_found("article with id", article_id), None
    return request_status.Status.ok(), article


@overload
def tags(
    session: Session, article_id: int, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, list[str] | None]: ...


@overload
def tags(
    session: Session, article_id: int, *, check_exists: Literal[False]
) -> tuple[request_status.Status, list[str]]: ...


def tags(
    session: Session, article_id: int, *, check_exists: bool = True
) -> tuple[request_status.Status, list[str] | None]:
    """Возвращает теги статьи.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        check_exists: проверять ли существование статьи.

    Returns:
        Кортеж (`Status`, list[str]):
            - OK и список тегов — если статья найдена.
            - NotFound и `None` — если статья не найдена.
    """
    if check_exists and is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id), None
    tags = (
        session.query(scheme.ArticleTag.tag_name)
        .where(scheme.ArticleTag.article_id == article_id)
        .all()
    )
    return request_status.Status.ok(), [tag[0] for tag in tags]


def _set_reaction(
    session: Session,
    article_id: int,
    username: str,
    reaction_type: ReactionType,
) -> request_status.Status:
    """Создаёт или переключает реакцию пользователя на статью атомарным UPSERT.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: кто ставит реакцию.
        reaction_type: целевой тип реакции (LIKE или DISLIKE).

    Returns:
        `Status`:
            - OK — реакция установлена.
            - NotFound — статья не найдена.
            - Forbidden — username является её автором.
    """
    username = username.lower()
    row = (
        session.query(scheme.Article.author_username)
        .where(scheme.Article.id == article_id, scheme.Article.is_deleted.is_(False))
        .first()
    )
    if row is None:
        return request_status.not_found("article with id", article_id)
    author_username = row[0]
    if author_username is not None and author_username.lower() == username:
        return request_status.Status.error(
            request_status.ErrorType.Forbidden,
            "User cannot like or dislike their own article",
        )
    # Единый INSERT ... ON DUPLICATE KEY UPDATE в article_reactions гарантирует
    # взаимоисключение лайка и дизлайка даже при параллельных запросах под
    # READ COMMITTED (см. decisions/0026-unified-reaction-tables.md).
    stmt = mysql_insert(scheme.ArticleReaction).values(
        article_id=article_id,
        username=username,
        reaction_type=reaction_type.value,
    )
    stmt = stmt.on_duplicate_key_update(reaction_type=stmt.inserted.reaction_type)
    session.execute(stmt)
    session.flush()
    return request_status.Status.ok()


def _remove_reaction(
    session: Session,
    article_id: int,
    username: str,
    reaction_type: ReactionType,
) -> request_status.Status:
    """Снимает реакцию указанного типа со статьи.

    Удаляется только строка с совпадающим `reaction_type`, чтобы снятие лайка
    не затрагивало дизлайк и наоборот.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: чья реакция снимается.
        reaction_type: удаляемый тип реакции (LIKE или DISLIKE).

    Returns:
        `Status`:
            - OK — реакции указанного типа нет.
            - NotFound — статья не найдена.
    """
    username = username.lower()
    if is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id)
    session.query(scheme.ArticleReaction).where(
        scheme.ArticleReaction.article_id == article_id,
        scheme.ArticleReaction.username == username,
        scheme.ArticleReaction.reaction_type == reaction_type.value,
    ).delete()
    session.flush()
    return request_status.Status.ok()


def like(session: Session, article_id: int, username: str) -> request_status.Status:
    """Ставит лайк username на статью, заодно снимая его дизлайк. Идемпотентно
    (это PUT): повторный вызов ничего не меняет.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: кто ставит лайк.

    Returns:
        `Status`:
            - OK — лайк стоит.
            - NotFound — статья не найдена.
            - Forbidden — username является её автором.
    """
    return _set_reaction(session, article_id, username, ReactionType.LIKE)


def dislike(session: Session, article_id: int, username: str) -> request_status.Status:
    """Ставит дизлайк username на статью, заодно снимая его лайк. Идемпотентно
    (это PUT): повторный вызов ничего не меняет.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: кто ставит дизлайк.

    Returns:
        `Status`:
            - OK — дизлайк стоит.
            - NotFound — статья не найдена.
            - Forbidden — username является её автором.
    """
    return _set_reaction(session, article_id, username, ReactionType.DISLIKE)


def remove_like(
    session: Session, article_id: int, username: str
) -> request_status.Status:
    """Снимает лайк username с статьи. Идемпотентно (это DELETE): если лайка
    нет, это не ошибка. Проверка авторства не нужна: автор не может поставить
    лайк, значит снимать ему нечего.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: чей лайк снимается.

    Returns:
        `Status`:
            - OK — лайка больше нет.
            - NotFound — статья не найдена.
    """
    return _remove_reaction(session, article_id, username, ReactionType.LIKE)


def remove_dislike(
    session: Session, article_id: int, username: str
) -> request_status.Status:
    """Снимает дизлайк username с статьи. Идемпотентно (это DELETE): если
    дизлайка нет, это не ошибка.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: чей дизлайк снимается.

    Returns:
        `Status`:
            - OK — дизлайка больше нет.
            - NotFound — статья не найдена.
    """
    return _remove_reaction(session, article_id, username, ReactionType.DISLIKE)


def _validate_feed_args(
    username: str | None,
    limit: int,
    cursor: article_feed.FeedCursor | None,
    feed: article_feed.FeedKind,
    period: article_feed.PopularPeriod,
    lower_date: int | None,
    upper_date: int | None,
    lower_rating: int | None,
    upper_rating: int | None,
) -> None:
    """Проверяет инварианты аргументов `feed_get` до построения SQL-запроса."""
    if limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")
    if feed == "personal" and username is None:
        raise ValueError("personal feed requires authenticated username")
    if feed == "popular" and (lower_date is not None or upper_date is not None):
        raise ValueError("popular feed does not accept lower_date/upper_date")
    if lower_date is not None and upper_date is not None and lower_date > upper_date:
        raise ValueError("lower_date must be less than or equal to upper_date")
    if (
        lower_rating is not None
        and upper_rating is not None
        and lower_rating > upper_rating
    ):
        raise ValueError("lower_rating must be less than or equal to upper_rating")
    if cursor is not None and (
        cursor.feed != feed or (feed == "popular" and cursor.period != period)
    ):
        raise ValueError("cursor does not match current feed parameters")


def feed_get(
    session: Session,
    username: str | None,
    limit: int,
    cursor: article_feed.FeedCursor | None,
    feed: article_feed.FeedKind,
    include: _FilterMap,
    exclude: _FilterMap,
    *,
    period: article_feed.PopularPeriod = article_feed.POPULAR_DEFAULT_PERIOD,
    lower_date: int | None = None,
    upper_date: int | None = None,
    lower_rating: int | None = None,
    upper_rating: int | None = None,
) -> tuple[list[int], str | None, bool]:
    """Возвращает порцию id статей для одной из трёх лент с keyset/cursor-пагинацией
    (см. decisions/0035-split-article-feeds.md).

    Читает `limit + 1` строк, чтобы без отдельного `COUNT(*)` определить признак
    `has_more` и закодировать `next_cursor` по последней возвращённой статье.

    Args:
        session: сессия SQLAlchemy.
        username: пользователь, для которого формируется лента (`None` для гостя).
        limit: максимальное число статей в ответе (> 0).
        cursor: позиция keyset-пагинации или `None` для начала ленты.
        feed: вид ленты — `"popular"`, `"new"` или `"personal"`.
        include: словарь с ключами "tags"/"authors" — статья должна им соответствовать.
        exclude: словарь с ключами "tags"/"authors" — статьи с ними исключаются.
        period: период окна для `feed == "popular"` (по умолчанию `"week"`).
        lower_date: нижняя граница `creation_date` (мс) для `"new"`/`"personal"`.
        upper_date: верхняя граница `creation_date` (мс) для `"new"`/`"personal"`.
        lower_rating: нижняя включительная граница `rating` или `None`.
        upper_rating: верхняя включительная граница `rating` или `None`.

    Returns:
        Кортеж `(article_ids, next_cursor, has_more)`. Если `has_more` равен `False`,
        `next_cursor` всегда `None`.

    Raises:
        ValueError: если `limit <= 0`, если `feed == "personal"` при `username=None`,
            если для `"popular"` переданы `lower_date`/`upper_date`, если `cursor`
            не соответствует `feed`/`period`, либо если `lower > upper`.
    """
    _validate_feed_args(
        username,
        limit,
        cursor,
        feed,
        period,
        lower_date,
        upper_date,
        lower_rating,
        upper_rating,
    )

    # Используем `== false()`, а не `.is_(False)`: в диалекте MySQL 8
    # `.is_(False)` компилируется в `IS false`, из-за чего оптимизатор не может
    # зафиксировать префикс `is_deleted` в составном индексе
    # `ix_articles_is_deleted_creation_date_id` и уходит в `Using filesort`.
    query = session.query(scheme.Article.id).where(scheme.Article.is_deleted == false())

    blocked_authors: Sequence[str] | None = None
    blocked_tags: Sequence[str] | None = None
    subscribed_authors: Sequence[str] = ()
    subscribed_tags: Sequence[str] = ()
    if username is not None:
        username = username.lower()
        if feed == "personal":
            # Когда нужны и чёрные списки, и подписки, читаем каждую таблицу
            # связей один раз (единый MVCC-снимок под READ COMMITTED), чтобы
            # при переключении цель не попала одновременно в оба фильтра.
            _, (subscribed_authors, blocked_authors) = user.get_user_relations(
                session, username, check_exists=False
            )
            _, (subscribed_tags, blocked_tags) = user.get_tag_relations(
                session, username, check_exists=False
            )

    query = article_feed.apply_exclude_filters(
        session,
        query,
        username,
        exclude,
        blocked_authors=blocked_authors,
        blocked_tags=blocked_tags,
    )
    query = article_feed.apply_include_filters(query, include)
    if feed == "personal" and username is not None:
        query = article_feed.apply_subscription_filter(
            query,
            subscribed_authors=subscribed_authors,
            subscribed_tags=subscribed_tags,
        )

    effective_lower_date = lower_date
    effective_upper_date = upper_date
    sort_by_rating = feed == "popular"
    if feed == "popular":
        # При первом запросе фиксируем нижнюю границу скользящего окна и
        # сохраняем её в next_cursor; на следующих страницах используем границу
        # из курсора, чтобы посты на краю периода не пропадали при листании.
        if cursor is not None:
            effective_lower_date = cursor.window_start
        else:
            effective_lower_date = article_feed.compute_popular_window_start(
                period, round(time.time() * 1000)
            )
        effective_upper_date = None

    sorted_query = article_feed.apply_sort_and_bounds(
        query,
        sort_by_rating=sort_by_rating,
        lower_date=effective_lower_date,
        upper_date=effective_upper_date,
        lower_rating=lower_rating,
        upper_rating=upper_rating,
        cursor=cursor,
    )

    rows = sorted_query.limit(limit + 1).all()
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    article_ids = [int(row[0]) for row in page_rows]

    next_cursor: str | None = None
    if has_more and page_rows:
        last_id, last_sort_value = page_rows[-1]
        if feed == "popular":
            next_cursor = article_feed.encode_cursor(
                article_feed.FeedCursor(
                    feed="popular",
                    period=period,
                    window_start=effective_lower_date,
                    sort_value=int(last_sort_value),
                    article_id=int(last_id),
                )
            )
        else:
            next_cursor = article_feed.encode_cursor(
                article_feed.FeedCursor(
                    feed=feed,
                    sort_value=int(last_sort_value),
                    article_id=int(last_id),
                )
            )

    return article_ids, next_cursor, has_more


def previews_by_ids(
    session: Session,
    article_ids: Sequence[int],
    username: str | None,
    *,
    raw_json: bool = False,
) -> dict[int, dict[str, object]]:
    """Загружает превью статей пакетом за константное число SQL-запросов O(1).

    Колонка `articles.body` не запрашивается. Удалённые или отсутствующие статьи
    не включаются в результат: при `READ COMMITTED` между выборкой ID в
    `feed_get` и сборкой превью статья может быть мягко удалена, и лента
    должна её пропустить, а не падать с 404.

    Args:
        session: сессия SQLAlchemy.
        article_ids: список id статей.
        username: пользователь, от чьего имени просматриваются превью
            (для `is_liked`/`is_disliked`), либо `None` для гостя.
        raw_json: если `True`, оставляет `article_preview` в виде сырой строки
            `SerializedJson` без `json.loads` для прямой вставки в HTTP-ответ.

    Returns:
        Словарь `{article_id: preview_dict}` только для существующих
        неудалённых статей.
    """
    unique_ids = list(dict.fromkeys(article_ids))
    if not unique_ids:
        return {}

    article_rows = (
        session.query(
            scheme.Article.id,
            scheme.Article.title,
            scheme.Article.creation_date,
            scheme.Article.article_preview,
            scheme.User.username,
            scheme.User.avatar,
            scheme.User.nickname,
            scheme.User.description,
            scheme.User.is_deleted.label("author_is_deleted"),
        )
        .join(scheme.User, scheme.User.username == scheme.Article.author_username)
        .where(scheme.Article.id.in_(unique_ids), scheme.Article.is_deleted.is_(False))
        .all()
    )
    if not article_rows:
        return {}

    existing_ids = [int(row.id) for row in article_rows]

    # Считаем лайки и дизлайки пакетом за один SQL-запрос по article_reactions:
    # единый MVCC-снимок под READ COMMITTED исключает рассинхронизацию при
    # переключении реакции, а классификация через SQL CASE гарантирует совпадение
    # с остальными SQL-агрегатами (включая унаследованную CI-схему).
    likes_by_id: dict[int, int] = {}
    dislikes_by_id: dict[int, int] = {}
    for art_id, likes_cnt, dislikes_cnt in (
        session.query(
            scheme.ArticleReaction.article_id,
            func.count(
                case(
                    (
                        scheme.ArticleReaction.reaction_type == ReactionType.LIKE.value,
                        1,
                    )
                )
            ),
            func.count(
                case(
                    (
                        scheme.ArticleReaction.reaction_type
                        == ReactionType.DISLIKE.value,
                        1,
                    )
                )
            ),
        )
        .where(scheme.ArticleReaction.article_id.in_(existing_ids))
        .group_by(scheme.ArticleReaction.article_id)
        .all()
    ):
        likes_by_id[int(art_id)] = int(likes_cnt)
        dislikes_by_id[int(art_id)] = int(dislikes_cnt)
    comments_by_id: dict[int, int] = {
        int(art_id): int(cnt)
        for art_id, cnt in session.query(scheme.Comment.article_id, func.count())
        .where(
            scheme.Comment.article_id.in_(existing_ids),
            scheme.Comment.is_deleted.is_(False),
        )
        .group_by(scheme.Comment.article_id)
        .all()
    }
    tags_by_id: dict[int, list[str]] = {aid: [] for aid in existing_ids}
    for art_id, tag_name in (
        session.query(scheme.ArticleTag.article_id, scheme.ArticleTag.tag_name)
        .where(scheme.ArticleTag.article_id.in_(existing_ids))
        .all()
    ):
        tags_by_id[int(art_id)].append(str(tag_name))

    liked_ids: set[int] = set()
    disliked_ids: set[int] = set()
    if username is not None:
        normalized_user = username.lower()
        for art_id, is_liked_flag, is_disliked_flag in (
            session.query(
                scheme.ArticleReaction.article_id,
                scheme.ArticleReaction.reaction_type == ReactionType.LIKE.value,
                scheme.ArticleReaction.reaction_type == ReactionType.DISLIKE.value,
            )
            .where(
                scheme.ArticleReaction.article_id.in_(existing_ids),
                scheme.ArticleReaction.username == normalized_user,
            )
            .all()
        ):
            if bool(is_liked_flag):
                liked_ids.add(int(art_id))
            elif bool(is_disliked_flag):
                disliked_ids.add(int(art_id))

    result: dict[int, dict[str, object]] = {}
    for row in article_rows:
        art_id = int(row.id)
        article_preview: object
        if raw_json:
            article_preview = SerializedJson(row.article_preview)
        else:
            loaded_preview = json.loads(row.article_preview)
            if not isinstance(loaded_preview, dict):
                raise TypeError("Article preview must be a JSON object")
            article_preview = loaded_preview
        author_preview = user.author_preview(
            username=str(row.username),
            nickname=row.nickname,
            avatar=row.avatar,
            description=row.description,
            is_deleted=bool(row.author_is_deleted),
        )
        likes_val = likes_by_id.get(art_id, 0)
        dislikes_val = dislikes_by_id.get(art_id, 0)
        result[art_id] = {
            "id": art_id,
            "title": row.title,
            "creation_date": row.creation_date,
            "author_preview": author_preview,
            "article_preview": article_preview,
            "likes": likes_val,
            "dislikes": dislikes_val,
            "rating": likes_val - dislikes_val,
            "comments_count": comments_by_id.get(art_id, 0),
            "tags": tags_by_id[art_id],
            "is_liked": art_id in liked_ids,
            "is_disliked": art_id in disliked_ids,
        }
    return result
