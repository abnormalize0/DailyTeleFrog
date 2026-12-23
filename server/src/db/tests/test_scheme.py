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
    """Проверяет, что составные индексы созданы в MySQL, внешние ключи
    сохранены, а дублирующие одиночные индексы по префиксным колонкам удалены.
    """
    comment_indexes = _index_columns_by_name(db_engine, "comments")
    assert comment_indexes.get("ix_comments_article_id_creation_date_id") == (
        "article_id",
        "creation_date",
        "id",
    )
    assert comment_indexes.get("ix_comments_author_username_is_deleted_article_id") == (
        "author_username",
        "is_deleted",
        "article_id",
    )
    assert ("article_id",) not in comment_indexes.values()
    assert ("author_username",) not in comment_indexes.values()

    comment_fks = inspect(db_engine).get_foreign_keys("comments")
    assert any(
        fk["constrained_columns"] == ["author_username"]
        and fk["referred_table"] == "users"
        and fk["referred_columns"] == ["username"]
        for fk in comment_fks
    )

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
    comments: list[scheme.Comment] = []
    for i in range(30):
        comment = scheme.Comment(
            article_id=articles[i % 3].id,
            author_username=f"author_{i % 3}",
            text=f"Comment {i}",
            creation_date=20_000 + i,
            parent_id=None,
            is_deleted=(i % 5 == 0),
        )
        session.add(comment)
        comments.append(comment)
    session.flush()
    # Наполняем таблицы реакций статей и комментариев, чтобы при JOIN в
    # `user.get_rating` оптимизатор начинал с `articles` и `comments` по их
    # составным индексам, а не с пустых таблиц реакций.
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
    for i, cmt in enumerate(comments):
        session.add(
            scheme.CommentReaction(
                comment_id=cmt.id,
                username=f"author_{(i + 1) % 3}",
                reaction_type=ReactionType.LIKE.value,
            )
        )
        session.add(
            scheme.CommentReaction(
                comment_id=cmt.id,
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

    # 3. Статьи и комментарии автора для расчёта рейтинга (`user.get_rating`):
    # покрывающие составные индексы по ведущей паре `(author_username,
    # is_deleted)` (`ref == 'const,const'`, `Using index`) в обоих подзапросах.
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

    comment_rating_rows = [row for row in rating_rows if row["table"] == "comments"]
    assert len(comment_rating_rows) == 1
    comment_rating_plan = comment_rating_rows[0]
    assert (
        comment_rating_plan["key"]
        == "ix_comments_author_username_is_deleted_article_id"
    )
    assert comment_rating_plan["type"] == "ref"
    assert comment_rating_plan["ref"] == "const,const"
    assert "Using index" in str(comment_rating_plan["Extra"] or "")


def test_comments_author_fk_and_deleted_rating_boundary(session: Session) -> None:
    """Негативно-граничный тест: `comments.author_username` сохраняет `RESTRICT`
    FK без дублирующего одиночного индекса, а `user.get_rating` игнорирует
    удалённые комментарии и комментарии к удалённым статьям.
    """
    author = scheme.User(
        username="comment_author",
        email="comment_author@example.com",
        nickname="Comment Author",
        password="hash",
        creation_date=1_000,
    )
    voter = scheme.User(
        username="comment_voter",
        email="comment_voter@example.com",
        nickname="Comment Voter",
        password="hash",
        creation_date=1_001,
    )
    session.add_all([author, voter])
    session.flush()

    active_article = scheme.Article(
        title="Active article",
        creation_date=2_000,
        body="[]",
        article_preview='{"text": "p", "image": ""}',
        author_username="comment_voter",
        is_deleted=False,
    )
    deleted_article = scheme.Article(
        title="Deleted article",
        creation_date=2_001,
        body="[]",
        article_preview='{"text": "p", "image": ""}',
        author_username="comment_voter",
        is_deleted=True,
    )
    session.add_all([active_article, deleted_article])
    session.flush()

    active_comment = scheme.Comment(
        article_id=active_article.id,
        author_username="comment_author",
        text="Visible comment",
        creation_date=3_000,
        parent_id=None,
        is_deleted=False,
    )
    deleted_comment = scheme.Comment(
        article_id=active_article.id,
        author_username="comment_author",
        text="Deleted comment",
        creation_date=3_001,
        parent_id=None,
        is_deleted=True,
    )
    comment_on_deleted_article = scheme.Comment(
        article_id=deleted_article.id,
        author_username="comment_author",
        text="Comment under deleted article",
        creation_date=3_002,
        parent_id=None,
        is_deleted=False,
    )
    session.add_all([active_comment, deleted_comment, comment_on_deleted_article])
    session.flush()

    session.add_all(
        [
            scheme.CommentReaction(
                comment_id=active_comment.id,
                username="comment_voter",
                reaction_type=ReactionType.LIKE.value,
            ),
            scheme.CommentReaction(
                comment_id=deleted_comment.id,
                username="comment_voter",
                reaction_type=ReactionType.LIKE.value,
            ),
            scheme.CommentReaction(
                comment_id=comment_on_deleted_article.id,
                username="comment_voter",
                reaction_type=ReactionType.LIKE.value,
            ),
        ]
    )
    session.flush()

    status, rating = db_user.get_rating(session, "comment_author")
    assert not status.is_error
    assert rating == 1

    # Негативный кейс: удаление пользователя, на которого ссылается
    # comments.author_username, блокируется FK RESTRICT в MySQL.
    with pytest.raises((IntegrityError, OperationalError)), session.begin_nested():
        session.execute(text("DELETE FROM users WHERE username = 'comment_author'"))

    # Граничный кейс: после мягкого удаления последнего активного комментария
    # рейтинг комментариев обнуляется.
    active_comment.is_deleted = True
    session.flush()
    status, rating = db_user.get_rating(session, "comment_author")
    assert not status.is_error
    assert rating == 0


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


def test_paired_string_column_lengths_match_shared_constants(
    db_engine: Engine,
    session: Session,
) -> None:
    """Проверяет, что парные колонки без FK (`tag_name`, `nickname`/`old_name`)
    используют общие константы длины в метаданных SQLAlchemy, DDL MySQL и при
    записи граничных/превышающих значений.
    """
    from sqlalchemy import String
    from sqlalchemy.exc import DataError

    from src.db.scheme.base import (
        NICKNAME_MAX_LENGTH,
        TAG_NAME_MAX_LENGTH,
        RelationType,
    )

    tables = scheme.Base.metadata.tables
    inspector = inspect(db_engine)
    paired_checks = (
        ("article_tags", "tag_name", "tag_relations", "tag_name", TAG_NAME_MAX_LENGTH),
        ("users", "nickname", "user_name_history", "old_name", NICKNAME_MAX_LENGTH),
    )

    for left_table, left_col, right_table, right_col, expected_len in paired_checks:
        left_type = tables[left_table].c[left_col].type
        right_type = tables[right_table].c[right_col].type
        assert isinstance(left_type, String)
        assert isinstance(right_type, String)
        assert left_type.length == expected_len
        assert right_type.length == expected_len
        assert left_type.length == right_type.length

        left_ddl = {c["name"]: c["type"] for c in inspector.get_columns(left_table)}[
            left_col
        ]
        right_ddl = {c["name"]: c["type"] for c in inspector.get_columns(right_table)}[
            right_col
        ]
        assert isinstance(left_ddl, String)
        assert isinstance(right_ddl, String)
        assert left_ddl.length == expected_len
        assert right_ddl.length == expected_len

    # Граничный и негативный сценарии на реальной MySQL: ровно N символов
    # сохраняется в обеих парных таблицах, а N + 1 отклоняется с DataError.
    max_nick = "n" * NICKNAME_MAX_LENGTH
    max_tag = "t" * TAG_NAME_MAX_LENGTH
    user = scheme.User(
        username="paired_len_user",
        email="paired_len@example.com",
        nickname=max_nick,
        password="hash",
        creation_date=1_000,
    )
    session.add(user)
    session.flush()

    article = scheme.Article(
        title="Paired length article",
        creation_date=2_000,
        body="[]",
        article_preview='{"text": "p", "image": ""}',
        author_username=user.username,
    )
    session.add(article)
    session.flush()

    session.add_all(
        [
            scheme.UserNameHistory(username=user.username, old_name=max_nick),
            scheme.ArticleTag(article_id=article.id, tag_name=max_tag),
            scheme.TagRelation(
                username=user.username,
                tag_name=max_tag,
                relation_type=RelationType.SUBSCRIPTION.value,
            ),
        ]
    )
    session.flush()

    over_nick = "n" * (NICKNAME_MAX_LENGTH + 1)
    over_tag = "t" * (TAG_NAME_MAX_LENGTH + 1)
    with pytest.raises(DataError), session.begin_nested():
        session.add(
            scheme.User(
                username="over_nick_user",
                email="over_nick@example.com",
                nickname=over_nick,
                password="hash",
                creation_date=1_001,
            )
        )
        session.flush()

    with pytest.raises(DataError), session.begin_nested():
        session.add(scheme.UserNameHistory(username=user.username, old_name=over_nick))
        session.flush()

    with pytest.raises(DataError), session.begin_nested():
        session.add(scheme.ArticleTag(article_id=article.id, tag_name=over_tag))
        session.flush()

    with pytest.raises(DataError), session.begin_nested():
        session.add(
            scheme.TagRelation(
                username=user.username,
                tag_name=over_tag,
                relation_type=RelationType.BLACKLIST.value,
            )
        )
        session.flush()
