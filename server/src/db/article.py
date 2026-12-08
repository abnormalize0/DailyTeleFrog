"""
Этот файл служит для хранения логики работы со статьями: публикация, лайки/дизлайки,
теги, превью и построение отфильтрованной/отсортированной ленты (pages_get).
"""

from . import article_feed, scheme
from .rows import add_if_missing, is_duplicate_entry_error
from .. import request_status
from collections.abc import Mapping, Sequence
import json
import time
from typing import NewType
from sqlalchemy import false, func, literal, select, union_all
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

# Уже провалидированная и сериализованная JSON-строка (ensure_ascii=False,
# allow_nan=False). NewType не даёт случайно передать обычную строку вроде title
# вместо JSON-поля и позволяет переиспользовать результат валидации без
# повторного json.dumps на границе БД.
SerializedJson = NewType("SerializedJson", str)

_JsonMap = Mapping[str, object]
_FilterMap = Mapping[str, Sequence[str]]
_StatusInt = tuple[request_status.Status, int | None]

# Верхний предел аргументов LIMIT/OFFSET в MySQL 8 (BIGINT UNSIGNED).
# Литерал больше 2**64 - 1 MySQL трактует как DECIMAL и отклоняет ошибкой 1064,
# а страниц за пределами этого смещения физически не может существовать.
_MYSQL_MAX_BIGINT_UNSIGNED = (1 << 64) - 1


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
    body: _JsonMap | SerializedJson,
    author: str,
    preview: _JsonMap | SerializedJson,
) -> int:
    """Создает статью и её предпоказ.

    Args:
        session: сессия SQLAlchemy.
        title: заголовок статьи.
        body: тело статьи (словарь для сериализации в JSON или уже готовый
            `SerializedJson` с границы API).
        author: username автора.
        preview: контент предпоказа (словарь для сериализации в JSON или уже
            готовый `SerializedJson` с границы API).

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
        preview
        if isinstance(preview, str)
        else json.dumps(preview, ensure_ascii=False, allow_nan=False)
    )
    article = scheme.Article(
        title=title,
        body=body_json,
        author_username=author,
        creation_date=round(time.time() * 1000),
    )
    session.add(article)
    session.flush()
    session.add(
        scheme.ArticlePreview(
            article_id=article.id,
            preview_content=preview_json,
        )
    )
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
    article = (
        session.query(scheme.Article).where(scheme.Article.id == article_id).scalar()
    )
    is_author = (
        article is not None
        and article.author_username is not None
        and article.author_username.lower() == username
    )
    if article is None or (article.is_deleted and not is_author):
        return request_status.not_found("article with id", article_id)
    if not is_author:
        return request_status.Status.error(
            request_status.ErrorType.Forbidden,
            "User cannot delete someone else's article",
        )
    article.is_deleted = True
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
        session.query(scheme.ArticleLike)
        .where(
            scheme.ArticleLike.article_id == article_id,
            scheme.ArticleLike.username == username,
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
        session.query(scheme.ArticleDislike)
        .where(
            scheme.ArticleDislike.article_id == article_id,
            scheme.ArticleDislike.username == username,
        )
        .scalar()
        is not None,
    )


def _count_likes(session: Session, article_id: int) -> int:
    """Считает лайки статьи без проверки существования (для внутреннего вызова).

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.

    Returns:
        Количество лайков.
    """
    return (
        session.query(scheme.ArticleLike)
        .where(scheme.ArticleLike.article_id == article_id)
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
        session.query(scheme.ArticleDislike)
        .where(scheme.ArticleDislike.article_id == article_id)
        .count()
    )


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

    Два скалярных подзапроса COUNT(*) в одном SELECT выполняются в едином
    MVCC-снимке даже под READ COMMITTED, поэтому likes, dislikes и вычисляемый
    из них rating не могут разойтись при параллельном переключении реакции.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.

    Returns:
        Кортеж `(likes, dislikes)`.
    """
    likes_subquery = (
        select(func.count())
        .select_from(scheme.ArticleLike)
        .where(scheme.ArticleLike.article_id == article_id)
        .scalar_subquery()
    )
    dislikes_subquery = (
        select(func.count())
        .select_from(scheme.ArticleDislike)
        .where(scheme.ArticleDislike.article_id == article_id)
        .scalar_subquery()
    )
    row = session.execute(select(likes_subquery, dislikes_subquery)).one()
    return int(row[0]), int(row[1])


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


def rating(
    session: Session, article_id: int, *, check_exists: bool = True
) -> _StatusInt:
    """Вычисляет рейтинг статьи (лайки минус дизлайки) за один SQL-запрос.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        check_exists: проверять ли существование статьи.

    Returns:
        Кортеж (`Status`, int):
            - OK и рейтинг — если статья найдена.
            - NotFound и `None` — если статья не найдена.
    """
    if check_exists and is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id), None
    likes_val, dislikes_val = _count_reactions(session, article_id)
    return request_status.Status.ok(), likes_val - dislikes_val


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


def preview(
    session: Session, article_id: int, *, check_exists: bool = True
) -> tuple[request_status.Status, dict[str, object] | None]:
    """Возвращает содержимое предпоказа статьи.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        check_exists: проверять ли существование статьи.

    Returns:
        Кортеж (`Status`, dict):
            - OK и содержимое предпоказа — если статья найдена.
            - NotFound и `None` — если статья не найдена.
    """
    if check_exists and is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id), None
    preview_raw = (
        session.query(scheme.ArticlePreview.preview_content)
        .where(scheme.ArticlePreview.article_id == article_id)
        .scalar()
    )
    if preview_raw is None:
        return request_status.not_found("article with id", article_id), None
    if not isinstance(loaded := json.loads(preview_raw), dict):
        raise TypeError("Article preview must be a JSON object")
    return request_status.Status.ok(), loaded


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
    session.query(scheme.ArticleDislike).where(
        scheme.ArticleDislike.article_id == article_id,
        scheme.ArticleDislike.username == username,
    ).delete()
    add_if_missing(
        session, scheme.ArticleLike, article_id=article_id, username=username
    )
    session.flush()
    return request_status.Status.ok()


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
    session.query(scheme.ArticleLike).where(
        scheme.ArticleLike.article_id == article_id,
        scheme.ArticleLike.username == username,
    ).delete()
    add_if_missing(
        session, scheme.ArticleDislike, article_id=article_id, username=username
    )
    session.flush()
    return request_status.Status.ok()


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
    username = username.lower()
    if is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id)
    session.query(scheme.ArticleLike).where(
        scheme.ArticleLike.article_id == article_id,
        scheme.ArticleLike.username == username,
    ).delete()
    return request_status.Status.ok()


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
    username = username.lower()
    if is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id)
    session.query(scheme.ArticleDislike).where(
        scheme.ArticleDislike.article_id == article_id,
        scheme.ArticleDislike.username == username,
    ).delete()
    return request_status.Status.ok()


def pages_get(
    session: Session,
    username: str | None,
    indexes: Sequence[int],
    page_size: int,
    include_nonsub: bool,
    sort_column: str,
    sort_direction: str,
    include: _FilterMap,
    exclude: _FilterMap,
    bounds: Mapping[str, int | float | None],
) -> dict[int, list[int]]:
    """Возвращает id статей по запрошенным страницам ленты с SQL-пагинацией.

    Смежные номера страниц объединяются в один SQL-запрос с общим `OFFSET` и
    `LIMIT`, а разреженные выполняются отдельными запросами, чтобы не выгружать
    промежуточные ID из БД в Python. Повторяющиеся индексы дедуплицируются с
    сохранением порядка первого появления.

    Args:
        session: сессия SQLAlchemy.
        username: пользователь, для которого формируется лента (`None` для
            неавторизованного).
        indexes: номера запрашиваемых страниц (нумерация с 0).
        page_size: максимальное число статей на одной странице (> 0).
        include_nonsub: если `False`, оставляет только статьи по подпискам username.
        sort_column: "creation_date" или "rating".
        sort_direction: "ascending" или "descending".
        include: словарь с ключами "tags"/"authors" — статья должна им соответствовать.
        exclude: словарь с ключами "tags"/"authors" — статьи с ними исключаются.
        bounds: словарь с ключами "upper"/"lower" — границы sort_column.

    Returns:
        Словарь `{номер_страницы: [article_id, ...]}` в порядке первого
        появления уникальных индексов из `indexes`.

    Raises:
        ValueError: если `page_size <= 0` или в `indexes` есть отрицательный номер.
    """
    if page_size <= 0:
        raise ValueError(f"page_size must be positive, got {page_size}")

    ranges = article_feed.group_contiguous_indexes(indexes)
    if not ranges:
        return {}

    pages_by_index: dict[int, list[int]] = {}
    executable_ranges: list[tuple[int, int]] = []
    for start_page, page_count in ranges:
        if start_page * page_size > _MYSQL_MAX_BIGINT_UNSIGNED:
            for offset_in_range in range(page_count):
                pages_by_index[start_page + offset_in_range] = []
        else:
            executable_ranges.append((start_page, page_count))

    if not executable_ranges:
        return {index: pages_by_index[index] for index in dict.fromkeys(indexes)}

    # Используем `== false()`, а не `.is_(False)`: в диалекте MySQL 8
    # `.is_(False)` компилируется в `IS false`, из-за чего оптимизатор не может
    # зафиксировать префикс `is_deleted` в составном индексе
    # `ix_articles_is_deleted_creation_date_id` и уходит в `Using filesort`.
    query = session.query(scheme.Article.id).where(scheme.Article.is_deleted == false())

    if username is not None:
        username = username.lower()

    query = article_feed.apply_exclude_filters(session, query, username, exclude)
    query = article_feed.apply_include_filters(query, include)
    if include_nonsub is False and username is not None:
        query = article_feed.apply_subscription_filter(session, query, username)
    query = article_feed.apply_sort_and_bounds(
        query, sort_column, sort_direction, bounds
    )

    for start_page, page_count in executable_ranges:
        offset = start_page * page_size
        limit = min(page_count * page_size, _MYSQL_MAX_BIGINT_UNSIGNED)
        rows = [row[0] for row in query.offset(offset).limit(limit).all()]
        for offset_in_range in range(page_count):
            page_index = start_page + offset_in_range
            slice_start = offset_in_range * page_size
            pages_by_index[page_index] = rows[slice_start : slice_start + page_size]

    return {index: pages_by_index[index] for index in dict.fromkeys(indexes)}


def previews_by_ids(
    session: Session, article_ids: Sequence[int], username: str | None
) -> dict[int, dict[str, object]]:
    """Загружает превью статей пакетом за константное число SQL-запросов O(1).

    Колонка `articles.body` не запрашивается. Удалённые или отсутствующие статьи
    не включаются в результат: при `READ COMMITTED` между выборкой ID в
    `pages_get` и сборкой превью статья может быть мягко удалена, и лента
    должна её пропустить, а не падать с 404.

    Args:
        session: сессия SQLAlchemy.
        article_ids: список id статей.
        username: пользователь, от чьего имени просматриваются превью
            (для `is_liked`/`is_disliked`), либо `None` для гостя.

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
            scheme.ArticlePreview.preview_content,
            scheme.User.username,
            scheme.User.avatar,
            scheme.User.nickname,
            scheme.User.description,
            scheme.User.is_deleted.label("author_is_deleted"),
        )
        .join(
            scheme.ArticlePreview,
            scheme.ArticlePreview.article_id == scheme.Article.id,
        )
        .join(scheme.User, scheme.User.username == scheme.Article.author_username)
        .where(scheme.Article.id.in_(unique_ids), scheme.Article.is_deleted.is_(False))
        .all()
    )
    if not article_rows:
        return {}

    existing_ids = [int(row.id) for row in article_rows]

    # Считаем лайки и дизлайки пакетом за один SQL-запрос (UNION ALL): единый
    # MVCC-снимок под READ COMMITTED исключает рассинхронизацию при переключении
    # реакции, а rating вычисляется из этих же значений без повторных COUNT(*).
    likes_select = (
        select(
            scheme.ArticleLike.article_id.label("article_id"),
            literal("like").label("kind"),
            func.count().label("cnt"),
        )
        .where(scheme.ArticleLike.article_id.in_(existing_ids))
        .group_by(scheme.ArticleLike.article_id)
    )
    dislikes_select = (
        select(
            scheme.ArticleDislike.article_id.label("article_id"),
            literal("dislike").label("kind"),
            func.count().label("cnt"),
        )
        .where(scheme.ArticleDislike.article_id.in_(existing_ids))
        .group_by(scheme.ArticleDislike.article_id)
    )
    likes_by_id: dict[int, int] = {}
    dislikes_by_id: dict[int, int] = {}
    for art_id, kind, cnt in session.execute(
        union_all(likes_select, dislikes_select)
    ).all():
        if kind == "like":
            likes_by_id[int(art_id)] = int(cnt)
        else:
            dislikes_by_id[int(art_id)] = int(cnt)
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
        liked_ids = {
            int(row[0])
            for row in session.query(scheme.ArticleLike.article_id)
            .where(
                scheme.ArticleLike.article_id.in_(existing_ids),
                scheme.ArticleLike.username == normalized_user,
            )
            .all()
        }
        disliked_ids = {
            int(row[0])
            for row in session.query(scheme.ArticleDislike.article_id)
            .where(
                scheme.ArticleDislike.article_id.in_(existing_ids),
                scheme.ArticleDislike.username == normalized_user,
            )
            .all()
        }

    result: dict[int, dict[str, object]] = {}
    for row in article_rows:
        art_id = int(row.id)
        if not isinstance(loaded_preview := json.loads(row.preview_content), dict):
            raise TypeError("Article preview must be a JSON object")
        if row.author_is_deleted:
            author_preview: dict[str, object] = {"is_deleted": True}
        else:
            author_preview = {
                "avatar": row.avatar,
                "nickname": row.nickname,
                "description": row.description,
                "username": str(row.username).lower(),
                "is_deleted": False,
            }
        likes_val = likes_by_id.get(art_id, 0)
        dislikes_val = dislikes_by_id.get(art_id, 0)
        result[art_id] = {
            "id": art_id,
            "title": row.title,
            "creation_date": row.creation_date,
            "author_preview": author_preview,
            "preview_content": loaded_preview,
            "likes": likes_val,
            "dislikes": dislikes_val,
            "rating": likes_val - dislikes_val,
            "comments_count": comments_by_id.get(art_id, 0),
            "tags": tags_by_id[art_id],
            "is_liked": art_id in liked_ids,
            "is_disliked": art_id in disliked_ids,
        }
    return result
