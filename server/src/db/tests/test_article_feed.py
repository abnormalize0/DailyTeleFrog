"""
Этот файл служит для хранения unit-тестов SQL-пагинации, сортировки и
группировки страниц ленты статей (src/db/article_feed.py и article.pages_get)
на настоящей MySQL.
"""

from collections.abc import Callable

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


def _compile_mysql(query: RowReturningQuery[int]) -> str:
    """Компилирует SQLAlchemy-запрос в строку SQL для диалекта MySQL."""
    return str(
        query.statement.compile(
            dialect=mysql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def test_group_contiguous_indexes_merges_and_deduplicates() -> None:
    """Смежные индексы объединяются в диапазоны, дубликаты убираются."""
    assert article_feed.group_contiguous_indexes([]) == []
    assert article_feed.group_contiguous_indexes([0]) == [(0, 1)]
    assert article_feed.group_contiguous_indexes([2, 0, 1, 2]) == [(0, 3)]
    assert article_feed.group_contiguous_indexes([0, 1000]) == [(0, 1), (1000, 1)]
    assert article_feed.group_contiguous_indexes([5, 1, 0, 3, 4, 1]) == [
        (0, 2),
        (3, 3),
    ]


def test_group_contiguous_indexes_rejects_negative() -> None:
    """Отрицательный индекс страницы должен отклоняться с ValueError."""
    with pytest.raises(ValueError, match="non-negative"):
        article_feed.group_contiguous_indexes([0, -1])


def test_apply_sort_and_bounds_adds_article_id_tie_breaker(session: Session) -> None:
    """ORDER BY должен содержать вторичный ключ id в направлении сортировки."""
    base = session.query(scheme.Article.id).where(scheme.Article.is_deleted.is_(False))

    for sort_column in ("creation_date", "rating"):
        desc_sql = _compile_mysql(
            article_feed.apply_sort_and_bounds(base, sort_column, "descending", {})
        )
        asc_sql = _compile_mysql(
            article_feed.apply_sort_and_bounds(base, sort_column, "ascending", {})
        )
        assert "id DESC" in desc_sql
        assert "id ASC" in asc_sql


def test_rating_sort_with_bounds_computes_rating_once(session: Session) -> None:
    """При sort_column='rating' с upper/lower подзапрос рейтинга вычисляется 1 раз."""
    base = session.query(scheme.Article.id).where(scheme.Article.is_deleted.is_(False))
    query = article_feed.apply_sort_and_bounds(
        base,
        sort_column="rating",
        sort_direction="descending",
        bounds={"upper": 10, "lower": -10},
    )
    sql = _compile_mysql(query)

    assert sql.count("FROM article_likes") == 1
    assert sql.count("FROM article_dislikes") == 1


def test_pages_get_tie_breaker_stability_across_pages(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Статьи с равными датами и рейтингами детерминированно делятся по страницам."""
    add_user("author")
    add_user("voter")
    ids = [_post_with_date(session, "author", 1000) for _ in range(7)]
    # Все статьи имеют равную дату (1000) и равный рейтинг (+1).
    for article_id in ids:
        article.like(session, article_id, "voter")

    for sort_column in ("creation_date", "rating"):
        desc_pages = article.pages_get(
            session,
            username=None,
            indexes=[0, 1, 2],
            page_size=3,
            include_nonsub=True,
            sort_column=sort_column,
            sort_direction="descending",
            include={},
            exclude={},
            bounds={},
        )
        expected_desc = list(reversed(ids))
        assert desc_pages == {
            0: expected_desc[0:3],
            1: expected_desc[3:6],
            2: expected_desc[6:7],
        }

        asc_pages = article.pages_get(
            session,
            username=None,
            indexes=[0, 1, 2],
            page_size=3,
            include_nonsub=True,
            sort_column=sort_column,
            sort_direction="ascending",
            include={},
            exclude={},
            bounds={},
        )
        assert asc_pages == {
            0: ids[0:3],
            1: ids[3:6],
            2: ids[6:7],
        }


def test_pages_get_edge_cases_and_validation(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Пустой indexes не делает SQL-запросов; невалидные аргументы дают ValueError."""
    add_user("author")
    _post_with_date(session, "author", 1000)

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
        assert (
            article.pages_get(
                session, None, [], 5, True, "creation_date", "descending", {}, {}, {}
            )
            == {}
        )
        assert executed_sql == []
    finally:
        event.remove(bind, "before_cursor_execute", capture_sql)

    with pytest.raises(ValueError, match="page_size"):
        article.pages_get(
            session, None, [0], 0, True, "creation_date", "descending", {}, {}, {}
        )
    with pytest.raises(ValueError, match="page_size"):
        article.pages_get(
            session, None, [0], -5, True, "creation_date", "descending", {}, {}, {}
        )
    with pytest.raises(ValueError, match="non-negative"):
        article.pages_get(
            session, None, [-1], 5, True, "creation_date", "descending", {}, {}, {}
        )


def test_pages_get_uses_sql_limit_offset_and_groups_ranges(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Лента пагинируется в SQL через LIMIT/OFFSET с группировкой диапазонов."""
    add_user("author")
    ids = [_post_with_date(session, "author", 1000) for _ in range(7)]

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
    bounds: dict[str, int | float | None] = {"upper": None, "lower": None}
    event.listen(bind, "before_cursor_execute", capture_sql)
    try:
        # Смежные индексы [0, 1] -> один SQL-запрос ленты с LIMIT/OFFSET.
        pages = article.pages_get(
            session,
            None,
            [0, 1],
            5,
            True,
            "creation_date",
            "descending",
            {},
            {},
            bounds,
        )
        contiguous_feed_queries = [
            sql for sql in executed_sql if "ORDER BY" in sql and "articles" in sql
        ]
        executed_sql.clear()

        # Разреженные индексы [0, 1000] -> два SQL-запроса с LIMIT/OFFSET.
        pages_sparse = article.pages_get(
            session,
            None,
            [0, 1000],
            5,
            True,
            "creation_date",
            "descending",
            {},
            {},
            bounds,
        )
        sparse_feed_queries = [
            sql for sql in executed_sql if "ORDER BY" in sql and "articles" in sql
        ]
    finally:
        event.remove(bind, "before_cursor_execute", capture_sql)

    assert pages == {0: list(reversed(ids))[:5], 1: list(reversed(ids))[5:]}
    assert len(contiguous_feed_queries) == 1
    assert "LIMIT" in contiguous_feed_queries[0]

    assert pages_sparse == {0: list(reversed(ids))[:5], 1000: []}
    assert len(sparse_feed_queries) == 2
    assert all("LIMIT" in sql for sql in sparse_feed_queries)


def test_pages_get_huge_index_beyond_mysql_bigint_returns_empty(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Индекс с offset > 2**64 - 1 возвращает пустую страницу без MySQL 1064."""
    add_user("author")
    article_id = _post_with_date(session, "author", 1000)
    huge_index = 10**20

    pages = article.pages_get(
        session,
        None,
        [0, huge_index],
        5,
        True,
        "creation_date",
        "descending",
        {},
        {},
        {},
    )
    assert pages == {0: [article_id], huge_index: []}

    only_huge = article.pages_get(
        session,
        None,
        [huge_index],
        5,
        True,
        "creation_date",
        "descending",
        {},
        {},
        {},
    )
    assert only_huge == {huge_index: []}

    huge_limit = article.pages_get(
        session,
        None,
        [0],
        10**20,
        True,
        "creation_date",
        "descending",
        {},
        {},
        {},
    )
    assert huge_limit == {0: [article_id]}
