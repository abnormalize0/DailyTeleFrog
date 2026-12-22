"""
Unit-тесты схемы БД (`src/db/scheme/`): наличие составных индексов в MySQL,
их использование в планах ключевых запросов (`EXPLAIN`) и поведение
`server_default=false()` / `NOT NULL` на колонках `is_deleted`.
"""

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager

import pytest
from sqlalchemy import Engine, event, inspect, text
from sqlalchemy.engine import Connection, ExecutionContext
from sqlalchemy.engine.interfaces import DBAPICursor
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from src.db import article as db_article
from src.db import article_feed as db_article_feed
from src.db import comment as db_comment
from src.db import scheme
from src.db import user as db_user
from src.db.scheme.base import ReactionType

_SqlParams = Sequence[object] | Mapping[str, object] | None


@contextmanager
def _capture_sql(engine: Engine) -> Iterator[list[tuple[str, _SqlParams]]]:
    """Перехватывает реальные SQL-запросы и параметры, отправляемые в MySQL."""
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

    event.listen(engine, "before_cursor_execute", _before_cursor_execute)
    try:
        yield captured
    finally:
        event.remove(engine, "before_cursor_execute", _before_cursor_execute)


def _explain_captured_rows(
    session: Session, statement: str, parameters: _SqlParams
) -> list[dict[str, object]]:
    """Выполняет `EXPLAIN` для перехваченного параметризованного SQL-запроса
    и возвращает все строки плана."""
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


def _explain_captured(
    session: Session, statement: str, parameters: _SqlParams
) -> dict[str, object]:
    """Выполняет `EXPLAIN` для перехваченного параметризованного SQL-запроса."""
    return _explain_captured_rows(session, statement, parameters)[0]


def _index_columns_by_name(
    engine: Engine, table_name: str
) -> dict[str, tuple[str, ...]]:
    """Возвращает словарь `{имя_индекса: (колонки...)}` для таблицы в MySQL.

    Args:
        engine: подключение к тестовой MySQL.
        table_name: имя таблицы.

    Returns:
        dict[str, tuple[str, ...]]: отображение имён индексов в кортеж имён колонок.
    """
    inspector = inspect(engine)
    return {
        str(idx["name"]): tuple(col for col in idx["column_names"] if col is not None)
        for idx in inspector.get_indexes(table_name)
    }


def test_composite_indexes_exist_in_mysql(db_engine: Engine) -> None:
    """Проверяет, что составные индексы созданы в MySQL, а дублирующие
    одиночные индексы по префиксным колонкам удалены.
    """
    comment_indexes = _index_columns_by_name(db_engine, "comments")
    assert comment_indexes.get("ix_comments_article_id_creation_date_id") == (
        "article_id",
        "creation_date",
        "id",
    )
    assert ("article_id",) not in comment_indexes.values()

    article_indexes = _index_columns_by_name(db_engine, "articles")
    assert article_indexes.get("ix_articles_is_deleted_creation_date_id") == (
        "is_deleted",
        "creation_date",
        "id",
    )
    assert article_indexes.get(
        "ix_articles_author_username_is_deleted_creation_date_id"
    ) == (
        "author_username",
        "is_deleted",
        "creation_date",
        "id",
    )
    assert ("author_username",) not in article_indexes.values()
    assert ("creation_date",) not in article_indexes.values()


def test_explain_uses_composite_indexes(
    db_engine: Engine,
    session: Session,
) -> None:
    """Проверяет по `EXPLAIN` реальных ORM-запросов, что ключевые выборки
    комментариев статьи, ленты по умолчанию и рейтинга автора используют
    составные индексы (`type == 'ref'`) без `Using filesort`.
    """
    # Наполняем таблицы достаточным количеством строк, чтобы оптимизатор MySQL
    # выбрал индексный доступ, а не тривиальный full scan из-за 1–2 строк.
    for i in range(3):
        session.add(
            scheme.User(
                username=f"author_{i}",
                email=f"author_{i}@example.com",
                nickname=f"Author {i}",
                password="hash",
                creation_date=1_000 + i,
            )
        )
    session.flush()

    articles: list[scheme.Article] = []
    for i in range(30):
        article = scheme.Article(
            title=f"Article {i}",
            creation_date=10_000 + i,
            body="[]",
            article_preview='{"text": "p", "image": ""}',
            author_username=f"author_{i % 3}",
            is_deleted=(i % 5 == 0),
        )
        session.add(article)
        articles.append(article)
    session.flush()

    target_article_id = articles[1].id
    for i in range(30):
        session.add(
            scheme.Comment(
                article_id=articles[i % 3].id,
                author_username=f"author_{i % 3}",
                text=f"Comment {i}",
                creation_date=20_000 + i,
                parent_id=None,
            )
        )
    # Наполняем таблицу реакций статей, чтобы при JOIN в `user.get_rating`
    # оптимизатор начинал с `articles` по
    # `ix_articles_author_username_is_deleted_creation_date_id`,
    # а не с пустой таблицы `article_reactions`.
    for i, art in enumerate(articles):
        session.add(
            scheme.ArticleReaction(
                article_id=art.id,
                username=f"author_{(i + 1) % 3}",
                reaction_type=ReactionType.LIKE.value,
            )
        )
        session.add(
            scheme.ArticleReaction(
                article_id=art.id,
                username=f"author_{(i + 2) % 3}",
                reaction_type=ReactionType.DISLIKE.value,
            )
        )
    session.flush()

    # 1. Комментарии статьи (`comment.from_article`): без `Using filesort`.
    with _capture_sql(db_engine) as captured:
        status, _ = db_comment.from_article(session, target_article_id)
    assert not status.is_error
    comment_queries = [
        item
        for item in captured
        if "FROM comments" in item[0] and "ORDER BY" in item[0]
    ]
    assert len(comment_queries) == 1
    comments_plan = _explain_captured(session, *comment_queries[0])
    assert comments_plan["type"] == "ref"
    assert comments_plan["key"] == "ix_comments_article_id_creation_date_id"
    assert "Using filesort" not in str(comments_plan["Extra"] or "")

    # 2. Лента статей по умолчанию (`article.feed_get`): покрывающий индекс
    # с `type == 'ref'` (префикс `is_deleted = false`) без `Using filesort`.
    with _capture_sql(db_engine) as captured:
        _, next_cursor, _ = db_article.feed_get(
            session,
            username=None,
            limit=5,
            cursor=None,
            include_nonsub=True,
            sort_column="creation_date",
            sort_direction="descending",
            include={},
            exclude={},
        )
    feed_queries = [
        item
        for item in captured
        if "FROM articles" in item[0] and "ORDER BY" in item[0]
    ]
    assert len(feed_queries) == 1
    feed_plan = _explain_captured(session, *feed_queries[0])
    assert feed_plan["type"] == "ref"
    assert feed_plan["key"] == "ix_articles_is_deleted_creation_date_id"
    assert "Using filesort" not in str(feed_plan["Extra"] or "")

    # 2.1. Вторая порция ленты по keyset-курсору использует range-скан по
    # составному индексу (не только префикс `is_deleted`), без `Using filesort`.
    assert next_cursor is not None
    parsed_cursor = db_article_feed.decode_cursor(
        next_cursor, "creation_date", "descending"
    )
    with _capture_sql(db_engine) as captured:
        db_article.feed_get(
            session,
            username=None,
            limit=5,
            cursor=parsed_cursor,
            include_nonsub=True,
            sort_column="creation_date",
            sort_direction="descending",
            include={},
            exclude={},
        )
    cursor_queries = [
        item
        for item in captured
        if "FROM articles" in item[0] and "ORDER BY" in item[0]
    ]
    assert len(cursor_queries) == 1
    cursor_plan = _explain_captured(session, *cursor_queries[0])
    assert cursor_plan["type"] == "range"
    assert cursor_plan["key"] == "ix_articles_is_deleted_creation_date_id"
    # 1 (is_deleted) + 8 (creation_date) + 4 (id) = 13 байт: используется весь ключ.
    assert int(str(cursor_plan["key_len"])) == 13
    assert "Using filesort" not in str(cursor_plan["Extra"] or "")

    # 3. Статьи автора для расчёта рейтинга (`user.get_rating`): покрывающий
    # составной индекс по обеим колонкам (`ref == 'const,const'`) в подзапросе
    # по реакциям статей (`article_reactions`).
    with _capture_sql(db_engine) as captured:
        status, _ = db_user.get_rating(session, "author_1")
    assert not status.is_error
    rating_queries = [
        item
        for item in captured
        if "FROM articles" in item[0] and "author_username" in item[0]
    ]
    assert len(rating_queries) == 1
    rating_rows = _explain_captured_rows(session, *rating_queries[0])
    article_index_rows = [
        row
        for row in rating_rows
        if row["table"] == "articles"
        and row["key"] == "ix_articles_author_username_is_deleted_creation_date_id"
    ]
    assert len(article_index_rows) == 1
    for row in article_index_rows:
        assert row["type"] == "ref"
        assert row["ref"] == "const,const"
        assert "Using index" in str(row["Extra"] or "")


def test_is_deleted_server_default_allows_raw_sql_insert(session: Session) -> None:
    """Проверяет, что прямая вставка в `users`, `articles` и `comments` без
    указания `is_deleted` работает в строгом `sql_mode` и проставляет `0` (`False`).
    """
    session.execute(
        text(
            "INSERT INTO users (username, email, nickname, password, creation_date) "
            "VALUES ('raw_user', 'raw_user@example.com', 'Raw', 'hash', 1000)"
        )
    )
    user_deleted = session.execute(
        text("SELECT is_deleted FROM users WHERE username = 'raw_user'")
    ).scalar_one()
    assert user_deleted == 0

    session.execute(
        text(
            "INSERT INTO articles "
            "(title, creation_date, body, article_preview, author_username) "
            'VALUES (\'Raw article\', 2000, \'[]\', \'{"text":"p","image":""}\', '
            "'raw_user')"
        )
    )
    article_id, article_deleted = session.execute(
        text("SELECT id, is_deleted FROM articles WHERE author_username = 'raw_user'")
    ).one()
    assert article_deleted == 0

    session.execute(
        text(
            "INSERT INTO comments (article_id, author_username, text, creation_date) "
            "VALUES (:aid, 'raw_user', 'Raw comment', 3000)"
        ),
        {"aid": article_id},
    )
    comment_deleted = session.execute(
        text("SELECT is_deleted FROM comments WHERE article_id = :aid"),
        {"aid": article_id},
    ).scalar_one()
    assert comment_deleted == 0


def test_is_deleted_rejects_null_on_raw_sql_insert(session: Session) -> None:
    """Негативный тест: явная передача `NULL` в `is_deleted` отклоняется самой
    БД (ограничение `NOT NULL` сохраняется вместе с `server_default=false()`).
    """
    with pytest.raises((IntegrityError, OperationalError)), session.begin_nested():
        session.execute(
            text(
                "INSERT INTO users "
                "(username, email, nickname, password, creation_date, is_deleted) "
                "VALUES ('null_user', 'null@example.com', 'Null', 'hash', 1000, "
                "NULL)"
            )
        )

    session.execute(
        text(
            "INSERT INTO users "
            "(username, email, nickname, password, creation_date, is_deleted) "
            "VALUES ('ok_user', 'ok@example.com', 'Ok', 'hash', 1000, FALSE)"
        )
    )
    with pytest.raises((IntegrityError, OperationalError)), session.begin_nested():
        session.execute(
            text(
                "INSERT INTO articles "
                "(title, creation_date, body, article_preview, author_username, "
                "is_deleted) "
                'VALUES (\'Null art\', 2000, \'[]\', \'{"text":"p","image":""}\', '
                "'ok_user', NULL)"
            )
        )

    session.execute(
        text(
            "INSERT INTO articles "
            "(title, creation_date, body, article_preview, author_username, "
            "is_deleted) "
            'VALUES (\'Ok art\', 2000, \'[]\', \'{"text":"p","image":""}\', '
            "'ok_user', FALSE)"
        )
    )
    article_id = session.execute(
        text("SELECT id FROM articles WHERE author_username = 'ok_user'")
    ).scalar_one()

    with pytest.raises((IntegrityError, OperationalError)), session.begin_nested():
        session.execute(
            text(
                "INSERT INTO comments "
                "(article_id, author_username, text, creation_date, is_deleted) "
                "VALUES (:aid, 'ok_user', 'Null comment', 3000, NULL)"
            ),
            {"aid": article_id},
        )
