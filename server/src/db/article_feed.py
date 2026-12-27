"""
Вспомогательные функции построения SQL-запроса лент статей для `article.feed_get`:
фильтрация по чёрным спискам, включениям, подпискам, диапазонам дат/рейтинга и
периоду популярной ленты, фиксированная сортировка по убыванию и keyset/cursor-
пагинация (см. decisions/0035-split-article-feeds.md).
"""

import base64
import binascii
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from typing import Literal

from sqlalchemy import (
    ColumnElement,
    SQLColumnExpression,
    and_,
    case,
    exists,
    false,
    or_,
    select,
)
from sqlalchemy import func as sqlfunc
from sqlalchemy.orm import Session
from sqlalchemy.orm.query import RowReturningQuery

from . import scheme
from .scheme.base import INT32_MAX, INT64_MAX, INT64_MIN, ReactionType, RelationType

# Единый источник правды для видов пользовательских лент и допустимых периодов
# «Популярной»: переиспользуется в SQL-слое (`article_feed`, `article`, `backend`)
# и в Pydantic-схемах (`src/api/schemas/articles.py`, OpenAPI 3.1). Порядок
# литералов `PopularPeriod` закреплён контрактом API (`openapi.json` и сообщения
# `must be one of [...]`).
FeedKind = Literal["popular", "new", "personal"]
PopularPeriod = Literal["day", "week", "month", "year", "all"]

POPULAR_DEFAULT_PERIOD: PopularPeriod = "week"

_MS_PER_DAY = 24 * 60 * 60 * 1000

# Длительность скользящих окон для ленты «Популярная» в миллисекундах
# (`None` для "all" означает отсутствие нижней границы даты публикации).
POPULAR_PERIOD_DURATION_MS: Mapping[PopularPeriod, int | None] = {
    "day": _MS_PER_DAY,
    "week": 7 * _MS_PER_DAY,
    "month": 30 * _MS_PER_DAY,
    "year": 365 * _MS_PER_DAY,
    "all": None,
}

_FEED_BY_NAME: Mapping[str, FeedKind] = {
    "popular": "popular",
    "new": "new",
    "personal": "personal",
}

_PERIOD_BY_NAME: Mapping[str, PopularPeriod] = {
    "day": "day",
    "week": "week",
    "month": "month",
    "year": "year",
    "all": "all",
}


def compute_popular_window_start(period: PopularPeriod, now_ms: int) -> int | None:
    """Вычисляет включительную нижнюю границу `creation_date` (мс) для `period`.

    Args:
        period: выбранный период ленты «Популярная».
        now_ms: текущее серверное время в миллисекундах с 1970 года.

    Returns:
        Нижняя граница `creation_date` (мс) или `None` для `period == "all"`.
    """
    duration_ms = POPULAR_PERIOD_DURATION_MS[period]
    if duration_ms is None:
        return None
    return now_ms - duration_ms


@dataclass(frozen=True)
class FeedCursor:
    """Позиция keyset-пагинации ленты статей с привязкой к ленте и периоду."""

    feed: FeedKind
    sort_value: int
    article_id: int
    period: PopularPeriod | None = None
    window_start: int | None = None


def encode_cursor(cursor: FeedCursor) -> str:
    """Кодирует `FeedCursor` в opaque base64url-строку без `=`."""
    if cursor.feed == "popular":
        if cursor.period is None:
            raise ValueError("popular cursor requires period")
        if (cursor.period == "all") != (cursor.window_start is None):
            raise ValueError("popular cursor window_start does not match period")
        payload_dict: dict[str, object] = {
            "f": cursor.feed,
            "p": cursor.period,
            "w": cursor.window_start,
            "v": cursor.sort_value,
            "id": cursor.article_id,
        }
    else:
        if cursor.period is not None or cursor.window_start is not None:
            raise ValueError("chronological cursor must not specify period or window")
        payload_dict = {
            "f": cursor.feed,
            "v": cursor.sort_value,
            "id": cursor.article_id,
        }
    payload = json.dumps(
        payload_dict,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(
    raw: str,
    feed: FeedKind,
    period: PopularPeriod | None = None,
) -> FeedCursor:
    """Декодирует и проверяет base64url-курсор на соответствие ленте и периоду.

    Сначала валидируются синтаксис, набор ключей, типы и границы `INT32`/`INT64`
    (нарушение -> `"invalid cursor"`), и только затем соответствие `feed`/`period`
    текущему запросу (нарушение -> `"cursor does not match current feed parameters"`).

    Args:
        raw: строка курсора из query-параметра `cursor`.
        feed: ожидаемый вид ленты ("popular", "new" или "personal").
        period: ожидаемый период для `feed == "popular"` (для хронологических
            лент должен быть `None`).

    Returns:
        Валидный `FeedCursor`.

    Raises:
        ValueError: если строка повреждена, выходит за границы или относится к
            другой ленте / другому `period`.
    """
    if (feed == "popular") != (period is not None):
        raise ValueError("period must be provided if and only if feed is 'popular'")

    if not raw or not raw.isascii() or len(raw) % 4 == 1:
        raise ValueError("invalid cursor")
    padded = raw + "=" * (-len(raw) % 4)
    try:
        decoded_bytes = base64.b64decode(padded, altchars=b"-_", validate=True)
        parsed: object = json.loads(decoded_bytes.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise ValueError("invalid cursor") from exc

    if not isinstance(parsed, dict):
        raise ValueError("invalid cursor")

    raw_feed = parsed.get("f")
    if not isinstance(raw_feed, str) or raw_feed not in _FEED_BY_NAME:
        raise ValueError("invalid cursor")
    parsed_feed = _FEED_BY_NAME[raw_feed]

    parsed_period: PopularPeriod | None = None
    parsed_window: int | None = None
    if parsed_feed == "popular":
        if set(parsed.keys()) != {"f", "p", "w", "v", "id"}:
            raise ValueError("invalid cursor")
        raw_period = parsed["p"]
        if not isinstance(raw_period, str) or raw_period not in _PERIOD_BY_NAME:
            raise ValueError("invalid cursor")
        parsed_period = _PERIOD_BY_NAME[raw_period]
        raw_window = parsed["w"]
        if parsed_period == "all":
            if raw_window is not None:
                raise ValueError("invalid cursor")
        else:
            if type(raw_window) is not int or not (
                INT64_MIN <= raw_window <= INT64_MAX
            ):
                raise ValueError("invalid cursor")
            parsed_window = raw_window
    else:
        if set(parsed.keys()) != {"f", "v", "id"}:
            raise ValueError("invalid cursor")

    raw_val = parsed["v"]
    raw_id = parsed["id"]
    # Ограничиваем id диапазоном INT32 (articles.id), а v — INT64 (creation_date
    # и агрегат rating), чтобы сверхбольшие числа не приводились в MySQL к DOUBLE
    # и не вызывали ER_ILLEGAL_VALUE_FOR_TYPE (1367).
    if (
        type(raw_val) is not int
        or type(raw_id) is not int
        or not (1 <= raw_id <= INT32_MAX)
        or not (INT64_MIN <= raw_val <= INT64_MAX)
    ):
        raise ValueError("invalid cursor")

    if parsed_feed != feed or (feed == "popular" and parsed_period != period):
        raise ValueError("cursor does not match current feed parameters")

    return FeedCursor(
        feed=parsed_feed,
        sort_value=raw_val,
        article_id=raw_id,
        period=parsed_period,
        window_start=parsed_window,
    )


def rating_expression() -> ColumnElement[int]:
    """Строит SQL-выражение рейтинга статьи (likes - dislikes) одним подзапросом.

    Args:
        None

    Returns:
        SQLAlchemy-выражение, пригодное для order_by/where на уровне запроса.
    """
    rating_delta = case(
        (scheme.ArticleReaction.reaction_type == ReactionType.LIKE.value, 1),
        (scheme.ArticleReaction.reaction_type == ReactionType.DISLIKE.value, -1),
        else_=0,
    )
    return (
        select(sqlfunc.coalesce(sqlfunc.sum(rating_delta), 0))
        .where(scheme.ArticleReaction.article_id == scheme.Article.id)
        .scalar_subquery()
    )


def apply_exclude_filters(
    session: Session,
    query: RowReturningQuery[int],
    username: str | None,
    exclude: Mapping[str, Sequence[str]],
    *,
    blocked_authors: Sequence[str] | None = None,
    blocked_tags: Sequence[str] | None = None,
) -> RowReturningQuery[int]:
    """Исключает из ленты указанных активных авторов, теги и чёрные списки пользователя.

    Удалённые аккаунты в `exclude["authors"]` игнорируются (трактуются как
    несуществующие), чтобы по фильтру нельзя было вычислить их статьи.

    Args:
        session: сессия SQLAlchemy.
        query: базовый запрос выборки id статей.
        username: нормализованный (lower) username пользователя или `None`.
        exclude: словарь с опциональными ключами "authors" и "tags".
        blocked_authors: заранее прочитанный чёрный список авторов (если задан,
            повторный запрос к `user_relations` не выполняется).
        blocked_tags: заранее прочитанный чёрный список тегов (если задан,
            повторный запрос к `tag_relations` не выполняется).

    Returns:
        Обновлённый запрос SQLAlchemy с условиями исключения.
    """
    exclude_authors = set(exclude.get("authors") or [])
    exclude_tags = set(exclude.get("tags") or [])

    if username is not None:
        if blocked_authors is not None:
            exclude_authors.update(blocked_authors)
        else:
            blocked_author_rows = (
                session.query(scheme.UserRelation.target_username)
                .where(
                    scheme.UserRelation.username == username,
                    scheme.UserRelation.relation_type == RelationType.BLACKLIST.value,
                )
                .all()
            )
            exclude_authors.update(row[0] for row in blocked_author_rows)

        if blocked_tags is not None:
            exclude_tags.update(blocked_tags)
        else:
            blocked_tag_rows = (
                session.query(scheme.TagRelation.tag_name)
                .where(
                    scheme.TagRelation.username == username,
                    scheme.TagRelation.relation_type == RelationType.BLACKLIST.value,
                )
                .all()
            )
            exclude_tags.update(row[0] for row in blocked_tag_rows)

    if exclude_authors:
        # Исключаем только активных авторов: удалённый аккаунт трактуется как
        # несуществующий, чтобы через exclude_authors нельзя было вычислить его
        # статьи (см. decisions/0005-soft-delete.md).
        active_excluded = select(scheme.User.username).where(
            scheme.User.username.in_(exclude_authors),
            scheme.User.is_deleted.is_(False),
        )
        query = query.where(scheme.Article.author_username.notin_(active_excluded))
    if exclude_tags:
        query = query.where(
            scheme.Article.id.notin_(
                select(scheme.ArticleTag.article_id).where(
                    scheme.ArticleTag.tag_name.in_(exclude_tags)
                )
            )
        )
    return query


def apply_include_filters(
    query: RowReturningQuery[int],
    include: Mapping[str, Sequence[str]],
) -> RowReturningQuery[int]:
    """Оставляет в ленте только статьи, соответствующие фильтрам включения.

    Удалённые аккаунты в `include["authors"]` игнорируются (трактуются как
    несуществующие), чтобы по фильтру нельзя было раскрыть их авторство.

    Args:
        query: запрос выборки id статей.
        include: словарь с опциональными ключами "authors" и "tags".

    Returns:
        Обновлённый запрос SQLAlchemy с условиями включения.
    """
    include_authors = include.get("authors")
    if include_authors:
        # Отбираем только активных авторов: удалённый аккаунт не должен
        # раскрывать своё авторство через include_authors
        # (см. decisions/0005-soft-delete.md).
        active_included = select(scheme.User.username).where(
            scheme.User.username.in_(include_authors),
            scheme.User.is_deleted.is_(False),
        )
        query = query.where(scheme.Article.author_username.in_(active_included))

    include_tags = include.get("tags")
    if include_tags:
        # Проверяем каждый тег отдельным EXISTS, а не COUNT(DISTINCT) == len(set):
        # MySQL (utf8mb4_0900_ai_ci) считает ["Game", "game"] или ["ёж", "еж"] одним
        # тегом, тогда как Python set оставляет оба элемента, и COUNT никогда бы не
        # совпал с размером множества.
        for tag in dict.fromkeys(include_tags):
            query = query.where(
                exists(
                    select(1).where(
                        scheme.ArticleTag.article_id == scheme.Article.id,
                        scheme.ArticleTag.tag_name == tag,
                    )
                )
            )
    return query


def apply_subscription_filter(
    query: RowReturningQuery[int],
    *,
    subscribed_authors: Sequence[str],
    subscribed_tags: Sequence[str],
) -> RowReturningQuery[int]:
    """Ограничивает ленту статьями по подпискам пользователя на авторов или теги.

    Args:
        query: запрос выборки id статей.
        subscribed_authors: список username авторов, на которых подписан пользователь.
        subscribed_tags: список тегов, на которые подписан пользователь.

    Returns:
        Обновлённый запрос SQLAlchemy; при отсутствии подписок выборка пуста.
    """
    subscription_filters = []
    if subscribed_authors:
        subscription_filters.append(
            scheme.Article.author_username.in_(subscribed_authors)
        )
    if subscribed_tags:
        subscription_filters.append(
            scheme.Article.id.in_(
                select(scheme.ArticleTag.article_id).where(
                    scheme.ArticleTag.tag_name.in_(subscribed_tags)
                )
            )
        )

    if subscription_filters:
        return query.where(or_(*subscription_filters))
    return query.where(false())


def _cursor_condition(
    order_expr: SQLColumnExpression[int],
    id_expr: SQLColumnExpression[int],
    cursor: FeedCursor,
) -> ColumnElement[bool]:
    """Строит keyset-предикат курсора по убыванию в дизъюнктивной форме.

    В MySQL 8.4 кортежное сравнение `(creation_date, id) < (v, id)` в паре с
    `is_deleted = false` не сворачивается в range-скан по составному индексу
    `ix_articles_is_deleted_creation_date_id` (план остаётся `ref` с `key_len=1`
    и перебирает весь пройденный префикс). Явная дизъюнкция позволяет оптимизатору
    перейти сразу к диапазону курсора (`type=range`, `key_len=13`).

    Args:
        order_expr: выражение основного ключа сортировки (`creation_date` или `rating`).
        id_expr: выражение вторичного ключа (`id`).
        cursor: позиция keyset-пагинации.

    Returns:
        SQL-условие строгого следования после позиции курсора по убыванию.
    """
    return or_(
        order_expr < cursor.sort_value,
        and_(order_expr == cursor.sort_value, id_expr < cursor.article_id),
    )


def apply_sort_and_bounds(
    query: RowReturningQuery[int],
    *,
    sort_by_rating: bool,
    lower_date: int | None = None,
    upper_date: int | None = None,
    lower_rating: int | None = None,
    upper_rating: int | None = None,
    cursor: FeedCursor | None = None,
) -> RowReturningQuery[int, int]:
    """Применяет границы дат/рейтинга, keyset-курсор и сортировку ленты по убыванию.

    Фильтры `lower_date`/`upper_date` применяются к `articles.creation_date` всегда
    и до вычисления рейтинга при `sort_by_rating=True`, чтобы сузить выборку по
    составному индексу `ix_articles_is_deleted_creation_date_id`.
    При хронологической сортировке (`sort_by_rating=False`) позиция курсора и
    границы рейтинга применяются напрямую в `WHERE` без производной таблицы,
    поэтому MySQL читает индекс в порядке убывания с диапазона курсора и вычисляет
    рейтинг только до набора `LIMIT` строк (без материализации и `Using filesort`).
    В `ORDER BY` всегда добавляется вторичный ключ `Article.id DESC` для стабильной
    keyset-пагинации (см. decisions/0035-split-article-feeds.md).

    Args:
        query: базовый запрос выборки id статей.
        sort_by_rating: `True` для сортировки `rating DESC, id DESC` («Популярная»),
            `False` для `creation_date DESC, id DESC` («Новая» и «Своя лента»).
        lower_date: нижняя включительная граница `creation_date` (мс) или `None`.
        upper_date: верхняя включительная граница `creation_date` (мс) или `None`.
        lower_rating: нижняя включительная граница `rating` или `None`.
        upper_rating: верхняя включительная граница `rating` или `None`.
        cursor: позиция keyset-пагинации или `None` для первой порции.

    Returns:
        Запрос SQLAlchemy, возвращающий пары `(article_id, sort_value)`.
    """
    if lower_date is not None:
        query = query.where(scheme.Article.creation_date >= lower_date)
    if upper_date is not None:
        query = query.where(scheme.Article.creation_date <= upper_date)

    order_expr: SQLColumnExpression[int]
    id_expr: SQLColumnExpression[int]
    result_query: RowReturningQuery[int, int]
    if sort_by_rating:
        # Вычисляем рейтинг один раз на отфильтрованную (в том числе по окну
        # периода) строку в подзапросе, чтобы не дублировать коррелированный
        # rating_expression() в SELECT, WHERE и ORDER BY.
        rated = query.add_columns(rating_expression().label("rating")).subquery(
            "rated_articles"
        )
        order_expr = rated.c.rating
        id_expr = rated.c.id
        result_query = query.session.query(id_expr, order_expr)
        if lower_rating is not None:
            result_query = result_query.where(rated.c.rating >= lower_rating)
        if upper_rating is not None:
            result_query = result_query.where(rated.c.rating <= upper_rating)
        if cursor is not None:
            result_query = result_query.where(
                _cursor_condition(order_expr, id_expr, cursor)
            )
    else:
        order_expr = scheme.Article.creation_date
        id_expr = scheme.Article.id
        if cursor is not None:
            query = query.where(_cursor_condition(order_expr, id_expr, cursor))
        # При сортировке по дате не строим производную таблицу ради фильтра рейтинга:
        # прямое условие в WHERE (BETWEEN при обеих границах сохраняет один подзапрос)
        # позволяет MySQL идти по индексу с позиции курсора без материализации.
        if lower_rating is not None and upper_rating is not None:
            query = query.where(rating_expression().between(lower_rating, upper_rating))
        elif lower_rating is not None:
            query = query.where(rating_expression() >= lower_rating)
        elif upper_rating is not None:
            query = query.where(rating_expression() <= upper_rating)
        result_query = query.with_entities(id_expr, order_expr)

    return result_query.order_by(order_expr.desc(), id_expr.desc())
