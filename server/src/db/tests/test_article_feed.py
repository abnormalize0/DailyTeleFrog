"""
Этот файл служит для хранения unit-тестов keyset/cursor-пагинации, сортировки и
независимых фильтров дат/рейтинга ленты статей (`src/db/article_feed.py` и
`article.feed_get`) на настоящей MySQL (см. decisions/0028).
"""

import base64
from collections.abc import Callable
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
import json
import re
from typing import cast

import pytest
from sqlalchemy import event, false, insert, text
from sqlalchemy.dialects import mysql
from sqlalchemy.engine import Connection, ExecutionContext
from sqlalchemy.engine.interfaces import DBAPICursor
from sqlalchemy.orm import Session
from sqlalchemy.orm.query import RowReturningQuery

from src.db import article, article_feed, scheme
from src.db import user
from src.db.scheme.base import ReactionType


def _post_with_date(session: Session, author: str, creation_date: int) -> int:
    """Создаёт статью с фиксированной датой создания для детерминированных тестов."""
    article_id = article.post(
        session,
        "title",
        [{"type": "text", "content": "b"}],
        author,
        {"text": "p", "image": ""},
    )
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
    assert "rated_articles" not in with_rating_sql
    assert "BETWEEN 0 AND 5" in with_rating_sql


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


def _extract_articles_actual_rows(explain_analyze: str) -> int:
    """Извлекает число фактически прочитанных строк `articles` из `EXPLAIN ANALYZE`."""
    match = re.search(
        r"on articles using ix_articles_is_deleted_creation_date_id[^\n]*"
        r"actual time=[^\n]*?rows=(\d+)",
        explain_analyze,
    )
    assert match is not None, f"Unexpected EXPLAIN ANALYZE output:\n{explain_analyze}"
    return int(match.group(1))


def _extract_reactions_subquery_loops(explain_analyze: str) -> int:
    """Извлекает число запусков (`loops`) доступа к `article_reactions`."""
    match = re.search(
        r"on article_reactions[^\n]*actual time=[^\n]*?loops=(\d+)",
        explain_analyze,
    )
    assert match is not None, f"Unexpected EXPLAIN ANALYZE output:\n{explain_analyze}"
    return int(match.group(1))


def test_feed_cursor_uses_index_range_scan_without_prefix_drift(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Глубокий курсор в хронологической ленте (с рейтингом и без, в обоих
    направлениях) использует range-скан по полному составному индексу
    (`is_deleted`, `creation_date`, `id` -> `key_len == 13`) без материализации,
    без `Using filesort` и без сканирования пройденного префикса.
    """
    add_user("author")
    add_user("voter")
    session.execute(
        insert(scheme.Article),
        [
            {
                "title": f"article_{i}",
                "creation_date": i,
                "body": "[]",
                "article_preview": '{"text":"p","image":""}',
                "author_username": "author",
                "is_deleted": False,
            }
            for i in range(1, 301)
        ],
    )
    session.flush()
    article_ids = [
        row[0]
        for row in session.query(scheme.Article.id)
        .order_by(scheme.Article.id.asc())
        .all()
    ]
    # Наполняем `article_reactions`, чтобы подзапрос рейтинга реально выполнялся
    # по индексу, а не отсекался оптимизатором как пустая таблица.
    session.execute(
        insert(scheme.ArticleReaction),
        [
            {
                "article_id": aid,
                "username": "voter",
                "reaction_type": ReactionType.LIKE.value,
            }
            for aid in article_ids
        ],
    )
    session.flush()

    base = session.query(scheme.Article.id).where(scheme.Article.is_deleted == false())
    # key_len индекса `(is_deleted TINYINT(1), creation_date BIGINT, id INT)`:
    # 1 + 8 + 4 = 13 байт (все три колонки NOT NULL). Проверка `== 13` ловит
    # потерю вторичного ключа `id` (при его потере `key_len` падает до 9).
    full_composite_key_len = 13

    direction_cases: tuple[
        tuple[article_feed.SortDirection, article_feed.FeedCursor], ...
    ] = (
        (
            "descending",
            article_feed.FeedCursor(
                sort_column="creation_date",
                sort_direction="descending",
                sort_value=30,
                article_id=article_ids[29],
            ),
        ),
        (
            "ascending",
            article_feed.FeedCursor(
                sort_column="creation_date",
                sort_direction="ascending",
                sort_value=270,
                article_id=article_ids[269],
            ),
        ),
    )

    rating_cases: tuple[tuple[int | None, int | None], ...] = (
        (None, None),
        (0, None),
        (None, 1),
    )

    for direction, deep_cursor in direction_cases:
        for lower_rating, upper_rating in rating_cases:
            query = article_feed.apply_sort_and_bounds(
                base,
                sort_column="creation_date",
                sort_direction=direction,
                lower_rating=lower_rating,
                upper_rating=upper_rating,
                cursor=deep_cursor,
            ).limit(21)
            sql = _compile_mysql(query)

            explain_rows = session.execute(text(f"EXPLAIN {sql}")).mappings().all()
            articles_row = next(r for r in explain_rows if r["table"] == "articles")
            assert articles_row["type"] == "range"
            assert articles_row["key"] == "ix_articles_is_deleted_creation_date_id"
            assert int(articles_row["key_len"]) == full_composite_key_len
            assert all(
                "Using filesort" not in str(r["Extra"] or "") for r in explain_rows
            )

            analyze_text = str(
                session.execute(text(f"EXPLAIN ANALYZE {sql}")).scalar_one()
            )
            assert "Materialize" not in analyze_text
            # Если бы сканировался пройденный префикс (~270 строк), чтений было бы > 21.
            assert _extract_articles_actual_rows(analyze_text) <= 21
            if lower_rating is not None or upper_rating is not None:
                assert _extract_reactions_subquery_loops(analyze_text) <= 21

    # И без курсора с фильтром рейтинга не должно быть материализации всех 300 строк.
    first_page_rated = article_feed.apply_sort_and_bounds(
        base,
        sort_column="creation_date",
        sort_direction="descending",
        lower_rating=0,
    ).limit(21)
    first_page_analyze = str(
        session.execute(
            text(f"EXPLAIN ANALYZE {_compile_mysql(first_page_rated)}")
        ).scalar_one()
    )
    assert "Materialize" not in first_page_analyze
    assert _extract_articles_actual_rows(first_page_analyze) <= 21
    assert _extract_reactions_subquery_loops(first_page_analyze) <= 21


def test_feed_cursor_stability_with_duplicate_dates_and_boundary_filters(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Набор с совпадающими датами и крайними фильтрами стабильно проходится
    в обоих направлениях и совпадает со сплошной сортировкой.
    """
    add_user("author")
    add_user("voter_1")
    add_user("voter_2")

    # Создаём статьи с группами одинаковых дат и разными рейтингами (-1, 0, +1, +2).
    dates = [100, 100, 100, 200, 200, 200, 200, 300, 300, 400]
    created: list[tuple[int, int, int]] = []
    for idx, dt in enumerate(dates):
        aid = _post_with_date(session, "author", dt)
        rating = 0
        if idx % 4 == 0:
            article.dislike(session, aid, "voter_1")
            rating = -1
        elif idx % 4 == 2:
            article.like(session, aid, "voter_1")
            rating = 1
        elif idx % 4 == 3:
            article.like(session, aid, "voter_1")
            article.like(session, aid, "voter_2")
            rating = 2
        created.append((aid, dt, rating))

    def _collect_all(
        direction: article_feed.SortDirection,
        limit: int,
        *,
        lower_date: int | None = None,
        upper_date: int | None = None,
        lower_rating: int | None = None,
        upper_rating: int | None = None,
    ) -> list[int]:
        collected: list[int] = []
        cursor: article_feed.FeedCursor | None = None
        while True:
            batch, next_cursor, has_more = article.feed_get(
                session,
                username=None,
                limit=limit,
                cursor=cursor,
                include_nonsub=True,
                sort_column="creation_date",
                sort_direction=direction,
                include={},
                exclude={},
                lower_date=lower_date,
                upper_date=upper_date,
                lower_rating=lower_rating,
                upper_rating=upper_rating,
            )
            collected.extend(batch)
            if not has_more:
                assert next_cursor is None
                break
            assert next_cursor is not None
            cursor = article_feed.decode_cursor(next_cursor, "creation_date", direction)
        return collected

    # 1. Полный проход в обоих направлениях (кратный и некратный размер страницы).
    for direction in cast(
        tuple[article_feed.SortDirection, ...], ("descending", "ascending")
    ):
        reverse = direction == "descending"
        expected_all = [
            aid
            for aid, _, _ in sorted(
                created, key=lambda item: (item[1], item[0]), reverse=reverse
            )
        ]
        for limit in (2, 3):
            assert _collect_all(direction, limit) == expected_all

        # 2. Крайние границы дат (в том числе схлопнутый диапазон lower == upper)
        # и диапазона рейтинга (включая обе границы одновременно).
        expected_filtered = [
            aid
            for aid, dt, r in sorted(
                created, key=lambda item: (item[1], item[0]), reverse=reverse
            )
            if 200 <= dt <= 200 and 0 <= r <= 1
        ]
        assert (
            _collect_all(
                direction,
                1,
                lower_date=200,
                upper_date=200,
                lower_rating=0,
                upper_rating=1,
            )
            == expected_filtered
        )

        # 2.1. Одиночный фильтр `upper_rating` без `lower_rating`.
        expected_upper_only = [
            aid
            for aid, _, r in sorted(
                created, key=lambda item: (item[1], item[0]), reverse=reverse
            )
            if r <= 0
        ]
        assert _collect_all(direction, 2, upper_rating=0) == expected_upper_only

        # 3. Граничный негативный сценарий: диапазон без совпадений даёт пустой ответ.
        assert _collect_all(direction, 5, lower_rating=10, upper_rating=20) == []

    # 4. Курсор за пределами всех дат возвращает пустую страницу без next_cursor.
    past_end = article_feed.FeedCursor("creation_date", "descending", 1, 1)
    batch, next_cursor, has_more = article.feed_get(
        session,
        username=None,
        limit=5,
        cursor=past_end,
        include_nonsub=True,
        sort_column="creation_date",
        sort_direction="descending",
        include={},
        exclude={},
    )
    assert batch == []
    assert next_cursor is None
    assert has_more is False


_SqlParams = Sequence[object] | Mapping[str, object] | None


@contextmanager
def _capture_feed_sql(session: Session) -> Iterator[list[tuple[str, _SqlParams]]]:
    """Перехватывает SQL и параметры реальных запросов `article.feed_get`."""
    captured: list[tuple[str, _SqlParams]] = []

    def _before_cursor_execute(
        _conn: Connection,
        _cursor: DBAPICursor,
        statement: str,
        parameters: _SqlParams,
        _context: ExecutionContext | None,
        _executemany: bool,
    ) -> None:
        captured.append((statement, parameters))

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", _before_cursor_execute)
    try:
        yield captured
    finally:
        event.remove(bind, "before_cursor_execute", _before_cursor_execute)


def _explain_sql_rows(
    session: Session, statement: str, parameters: _SqlParams
) -> list[dict[str, object]]:
    """Выполняет `EXPLAIN` для перехваченного параметризованного SQL-запроса."""
    raw_conn = session.connection().connection
    cursor = raw_conn.cursor()
    try:
        cursor.execute(f"EXPLAIN {statement}", parameters)
        assert cursor.description is not None
        columns = [str(col[0]) for col in cursor.description]
        rows = cursor.fetchall()
        assert rows
        return [dict(zip(columns, row, strict=True)) for row in rows]
    finally:
        cursor.close()


def _explain_analyze_sql(
    session: Session, statement: str, parameters: _SqlParams
) -> str:
    """Выполняет `EXPLAIN ANALYZE` для перехваченного параметризованного SQL-запроса."""
    raw_conn = session.connection().connection
    cursor = raw_conn.cursor()
    try:
        cursor.execute(f"EXPLAIN ANALYZE {statement}", parameters)
        row = cursor.fetchone()
        assert row is not None
        return str(row[0])
    finally:
        cursor.close()


def _extract_index_actual_rows(explain_analyze: str, index_name: str) -> int:
    """Извлекает число фактически прочитанных строк `articles` по индексу."""
    match = re.search(
        rf"on articles using {re.escape(index_name)}[^\n]*"
        r"actual time=[^\n]*?rows=(\d+)",
        explain_analyze,
    )
    assert match is not None, f"Unexpected EXPLAIN ANALYZE output:\n{explain_analyze}"
    return int(match.group(1))


def test_author_feed_uses_composite_index_without_filesort(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Лента одного автора (`include_authors=[single]`) на 1-й и глубокой
    курсорной страницах в обоих направлениях сортировки по `creation_date`
    использует составной индекс
    `ix_articles_author_username_is_deleted_creation_date_id` без
    `Using filesort` и читает не более `limit + 1` строк.
    """
    for i in range(6):
        add_user(f"author_{i}")

    # 300 статей: 90 у `author_0` (75 активных + 15 удалённых) и 210 у прочих
    # авторов. Часть дат совпадает, чтобы задействовать tie-breaker `id`.
    rows_to_insert: list[dict[str, object]] = []
    for i in range(90):
        rows_to_insert.append(
            {
                "title": f"author_0_art_{i}",
                "creation_date": 10_000 + (i // 2) * 10,
                "body": "[]",
                "article_preview": '{"text":"p","image":""}',
                "author_username": "author_0",
                "is_deleted": (i % 6 == 0),
            }
        )
    for i in range(210):
        rows_to_insert.append(
            {
                "title": f"other_art_{i}",
                "creation_date": 10_000 + i * 5,
                "body": "[]",
                "article_preview": '{"text":"p","image":""}',
                "author_username": f"author_{1 + (i % 5)}",
                "is_deleted": (i % 7 == 0),
            }
        )
    session.execute(insert(scheme.Article), rows_to_insert)
    session.flush()

    active_author0 = [
        (int(row[0]), int(row[1]))
        for row in session.query(scheme.Article.id, scheme.Article.creation_date)
        .where(
            scheme.Article.author_username == "author_0",
            scheme.Article.is_deleted == false(),
        )
        .all()
    ]
    assert len(active_author0) == 75

    index_name = "ix_articles_author_username_is_deleted_creation_date_id"
    # author_username VARCHAR(32) utf8mb4 (2 + 32*4 = 130) + is_deleted TINYINT(1) (1).
    prefix_key_len = 131
    # Полный ключ: 131 + creation_date BIGINT (8) + id INT (4) = 143 байта.
    full_key_len = 143
    limit = 10

    for direction in cast(
        tuple[article_feed.SortDirection, ...], ("descending", "ascending")
    ):
        reverse = direction == "descending"
        ordered = sorted(
            active_author0, key=lambda item: (item[1], item[0]), reverse=reverse
        )

        # 1. Первая страница без курсора: ref/range-скан по индексу автора без filesort.
        with _capture_feed_sql(session) as captured:
            first_batch, first_cursor, first_has_more = article.feed_get(
                session,
                username=None,
                limit=limit,
                cursor=None,
                include_nonsub=True,
                sort_column="creation_date",
                sort_direction=direction,
                include={"authors": ["author_0"]},
                exclude={},
            )
        assert first_batch == [aid for aid, _ in ordered[:limit]]
        assert first_has_more is True
        assert first_cursor is not None

        first_queries = [
            item
            for item in captured
            if "FROM articles" in item[0] and "ORDER BY" in item[0]
        ]
        assert len(first_queries) == 1
        first_explain = _explain_sql_rows(session, *first_queries[0])
        first_art_row = next(r for r in first_explain if r["table"] == "articles")
        assert all("Using filesort" not in str(r["Extra"] or "") for r in first_explain)
        assert first_art_row["key"] == index_name
        assert first_art_row["type"] in ("ref", "range")
        assert int(str(first_art_row["key_len"])) >= prefix_key_len

        first_analyze = _explain_analyze_sql(session, *first_queries[0])
        assert "Sort:" not in first_analyze
        assert "Using filesort" not in first_analyze
        assert _extract_index_actual_rows(first_analyze, index_name) <= limit + 1

        # 2. Глубокая курсорная страница (после 50-й статьи автора): range-скан
        # по полному ключу (143 байта), без filesort и без чтения пройденного префикса.
        cursor_aid, cursor_dt = ordered[49]
        deep_cursor = article_feed.FeedCursor(
            sort_column="creation_date",
            sort_direction=direction,
            sort_value=cursor_dt,
            article_id=cursor_aid,
        )
        with _capture_feed_sql(session) as captured:
            deep_batch, deep_cursor_next, deep_has_more = article.feed_get(
                session,
                username=None,
                limit=limit,
                cursor=deep_cursor,
                include_nonsub=True,
                sort_column="creation_date",
                sort_direction=direction,
                include={"authors": ["author_0"]},
                exclude={},
            )
        assert deep_batch == [aid for aid, _ in ordered[50 : 50 + limit]]
        assert deep_has_more is True
        assert deep_cursor_next is not None

        deep_queries = [
            item
            for item in captured
            if "FROM articles" in item[0] and "ORDER BY" in item[0]
        ]
        assert len(deep_queries) == 1
        deep_explain = _explain_sql_rows(session, *deep_queries[0])
        deep_art_row = next(r for r in deep_explain if r["table"] == "articles")
        assert all("Using filesort" not in str(r["Extra"] or "") for r in deep_explain)
        assert deep_art_row["key"] == index_name
        assert deep_art_row["type"] == "range"
        assert int(str(deep_art_row["key_len"])) == full_key_len

        deep_analyze = _explain_analyze_sql(session, *deep_queries[0])
        assert "Sort:" not in deep_analyze
        assert "Using filesort" not in deep_analyze
        assert _extract_index_actual_rows(deep_analyze, index_name) <= limit + 1


def test_author_feed_boundary_deleted_and_missing_authors(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Граничные и негативные сценарии ленты автора: мягко удалённый автор,
    несуществующий автор и курсор за пределами публикаций автора.
    """
    add_user("active_author")
    add_user("deleted_author")
    _post_with_date(session, "active_author", 5_000)
    _post_with_date(session, "deleted_author", 6_000)
    assert not user.delete(session, "deleted_author").is_error

    # Мягко удалённый автор не раскрывает свои статьи через include_authors.
    assert article.feed_get(
        session,
        username=None,
        limit=10,
        cursor=None,
        include_nonsub=True,
        sort_column="creation_date",
        sort_direction="descending",
        include={"authors": ["deleted_author"]},
        exclude={},
    ) == ([], None, False)

    # Несуществующий автор даёт пустую ленту.
    assert article.feed_get(
        session,
        username=None,
        limit=10,
        cursor=None,
        include_nonsub=True,
        sort_column="creation_date",
        sort_direction="descending",
        include={"authors": ["ghost_author"]},
        exclude={},
    ) == ([], None, False)

    # Курсор за пределами всех дат активного автора даёт пустую страницу.
    past_end = article_feed.FeedCursor("creation_date", "descending", 1, 1)
    assert article.feed_get(
        session,
        username=None,
        limit=10,
        cursor=past_end,
        include_nonsub=True,
        sort_column="creation_date",
        sort_direction="descending",
        include={"authors": ["active_author"]},
        exclude={},
    ) == ([], None, False)
