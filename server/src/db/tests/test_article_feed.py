"""
Этот файл служит для хранения unit-тестов keyset/cursor-пагинации, сортировки и
независимых фильтров дат/рейтинга ленты статей (`src/db/article_feed.py` и
`article.feed_get`) на настоящей MySQL (см. decisions/0028).
"""

import base64
from collections.abc import Callable
import json
from typing import cast

import pytest
from sqlalchemy import event
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Session
from sqlalchemy.orm.query import RowReturningQuery

from src.db import article, article_feed, scheme


def _post_with_date(session: Session, author: str, creation_date: int) -> int:
    """Создаёт статью с фиксированной датой создания для детерминированных тестов."""
    article_id = article.post(session, "title", {}, author, {})
    article_row = session.get(scheme.Article, article_id)
    assert article_row is not None
    article_row.creation_date = creation_date
    session.flush()
    return article_id


def _compile_mysql(query: RowReturningQuery[int, int]) -> str:
    """Компилирует SQLAlchemy-запрос в строку SQL для диалекта MySQL."""
    return str(
        query.statement.compile(
            dialect=mysql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def test_cursor_encode_decode_roundtrip_and_validation() -> None:
    """Курсор корректно кодируется/декодируется и отклоняет повреждённые значения."""
    cursor = article_feed.FeedCursor(
        sort_column="creation_date",
        sort_direction="descending",
        sort_value=1733673600000,
        article_id=42,
    )
    encoded = article_feed.encode_cursor(cursor)
    assert article_feed.decode_cursor(encoded, "creation_date", "descending") == cursor

    with pytest.raises(ValueError, match="sort parameters"):
        article_feed.decode_cursor(encoded, "rating", "descending")
    with pytest.raises(ValueError, match="sort parameters"):
        article_feed.decode_cursor(encoded, "creation_date", "ascending")

    for bad_raw in ("", "!!!", "a", "not-valid-base64", "e30"):
        with pytest.raises(ValueError, match="invalid cursor"):
            article_feed.decode_cursor(bad_raw, "creation_date", "descending")

    # bool и article_id <= 0 должны отклоняться.
    for bad_payload in (
        {"s": "creation_date", "d": "descending", "v": True, "id": 1},
        {"s": "creation_date", "d": "descending", "v": 100, "id": 0},
        {"s": "creation_date", "d": "descending", "v": 100, "id": -5},
        {"s": "creation_date", "d": "descending", "v": "100", "id": 1},
    ):
        raw = (
            base64.urlsafe_b64encode(json.dumps(bad_payload).encode("ascii"))
            .decode("ascii")
            .rstrip("=")
        )
        with pytest.raises(ValueError, match="invalid cursor"):
            article_feed.decode_cursor(raw, "creation_date", "descending")


def test_apply_sort_and_bounds_adds_article_id_tie_breaker(session: Session) -> None:
    """ORDER BY должен содержать вторичный ключ id в направлении сортировки."""
    base = session.query(scheme.Article.id).where(scheme.Article.is_deleted.is_(False))

    for sort_column in cast(
        tuple[article_feed.SortColumn, ...], ("creation_date", "rating")
    ):
        desc_sql = _compile_mysql(
            article_feed.apply_sort_and_bounds(base, sort_column, "descending")
        )
        asc_sql = _compile_mysql(
            article_feed.apply_sort_and_bounds(base, sort_column, "ascending")
        )
        assert "id DESC" in desc_sql
        assert "id ASC" in asc_sql


def test_rating_sort_applies_date_bounds_before_rating_subquery(
    session: Session,
) -> None:
    """При sort_column='rating' фильтр дат попадает внутрь подзапроса rated_articles."""
    base = session.query(scheme.Article.id).where(scheme.Article.is_deleted.is_(False))
    query = article_feed.apply_sort_and_bounds(
        base,
        sort_column="rating",
        sort_direction="descending",
        lower_date=1000,
        upper_date=2000,
        lower_rating=-10,
        upper_rating=10,
    )
    sql = _compile_mysql(query)

    assert sql.count("FROM article_reactions") == 1
    assert "articles.creation_date >= 1000" in sql
    assert "articles.creation_date <= 2000" in sql
    assert "rated_articles.rating >= -10" in sql
    assert "rated_articles.rating <= 10" in sql


def test_date_sort_builds_rating_subquery_only_when_rating_bounds_set(
    session: Session,
) -> None:
    """При sort_column='creation_date' рейтинг считается только при наличии границ."""
    base = session.query(scheme.Article.id).where(scheme.Article.is_deleted.is_(False))

    no_rating_sql = _compile_mysql(
        article_feed.apply_sort_and_bounds(
            base,
            sort_column="creation_date",
            sort_direction="descending",
            lower_date=1000,
        )
    )
    assert "article_reactions" not in no_rating_sql

    with_rating_sql = _compile_mysql(
        article_feed.apply_sort_and_bounds(
            base,
            sort_column="creation_date",
            sort_direction="descending",
            lower_rating=0,
            upper_rating=5,
        )
    )
    assert with_rating_sql.count("FROM article_reactions") == 1
    assert "rated_articles.rating >= 0" in with_rating_sql
    assert "rated_articles.rating <= 5" in with_rating_sql


def test_feed_get_tie_breaker_stability_across_cursors(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Статьи с равными датами и рейтингами детерминированно проходятся по курсору."""
    add_user("author")
    add_user("voter")
    ids = [_post_with_date(session, "author", 1000) for _ in range(7)]
    for article_id in ids:
        article.like(session, article_id, "voter")

    for sort_column in cast(
        tuple[article_feed.SortColumn, ...], ("creation_date", "rating")
    ):
        for sort_direction, expected in (
            ("descending", list(reversed(ids))),
            ("ascending", ids),
        ):
            direction = cast(article_feed.SortDirection, sort_direction)
            collected: list[int] = []
            cursor: article_feed.FeedCursor | None = None
            chunks = 0
            while True:
                batch, next_cursor, has_more = article.feed_get(
                    session,
                    username=None,
                    limit=3,
                    cursor=cursor,
                    include_nonsub=True,
                    sort_column=sort_column,
                    sort_direction=direction,
                    include={},
                    exclude={},
                )
                collected.extend(batch)
                chunks += 1
                if not has_more:
                    assert next_cursor is None
                    break
                assert next_cursor is not None
                cursor = article_feed.decode_cursor(next_cursor, sort_column, direction)
            assert chunks == 3
            assert collected == expected


def test_feed_get_validation_errors(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Невалидные limit, include_nonsub=False для гостя и lower > upper: ValueError."""
    add_user("author")
    _post_with_date(session, "author", 1000)

    with pytest.raises(ValueError, match="limit"):
        article.feed_get(
            session, None, 0, None, True, "creation_date", "descending", {}, {}
        )
    with pytest.raises(ValueError, match="limit"):
        article.feed_get(
            session, None, -5, None, True, "creation_date", "descending", {}, {}
        )
    with pytest.raises(ValueError, match="include_nonsub=False"):
        article.feed_get(
            session, None, 5, None, False, "creation_date", "descending", {}, {}
        )
    with pytest.raises(ValueError, match="lower_date"):
        article.feed_get(
            session,
            None,
            5,
            None,
            True,
            "creation_date",
            "descending",
            {},
            {},
            lower_date=200,
            upper_date=100,
        )
    with pytest.raises(ValueError, match="lower_rating"):
        article.feed_get(
            session,
            None,
            5,
            None,
            True,
            "rating",
            "descending",
            {},
            {},
            lower_rating=5,
            upper_rating=1,
        )


def test_feed_get_uses_single_sql_query_without_offset(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Лента пагинируется одним SQL-запросом с LIMIT и без OFFSET."""
    add_user("author")
    ids = [_post_with_date(session, "author", 1000 + i) for i in range(7)]

    executed_sql: list[str] = []

    def capture_sql(
        _conn: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: object,
    ) -> None:
        executed_sql.append(statement)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", capture_sql)
    try:
        batch1, next_cursor, has_more = article.feed_get(
            session,
            None,
            5,
            None,
            True,
            "creation_date",
            "descending",
            {},
            {},
        )
        assert has_more is True
        assert next_cursor is not None
        cursor = article_feed.decode_cursor(next_cursor, "creation_date", "descending")
        batch2, next_cursor2, has_more2 = article.feed_get(
            session,
            None,
            5,
            cursor,
            True,
            "creation_date",
            "descending",
            {},
            {},
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture_sql)

    feed_queries = [
        sql for sql in executed_sql if "ORDER BY" in sql and "articles" in sql
    ]
    assert len(feed_queries) == 2
    assert all("LIMIT" in sql and "OFFSET" not in sql for sql in feed_queries)
    assert batch1 == list(reversed(ids))[:5]
    assert batch2 == list(reversed(ids))[5:]
    assert has_more2 is False
    assert next_cursor2 is None
