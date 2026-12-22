"""
Тесты канонических значений `relation_type` в MySQL (`user_relations`,
`tag_relations`): запрет неканонических вариантов (регистр, диакритика,
хвостовые пробелы, пустая и неизвестная строка), сохранение CI-сравнения
для идентификаторов, согласованность одиночных, парных и ленточных чтений,
а также согласованное поведение на унаследованной CI-схеме с неканонической
записью (задача 0147 / AUD-20261221-574fa5f-001).
"""

from collections.abc import Callable

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from src.db import article, user
from src.db.scheme.base import RelationType
from src.tests.db_guard import reset_test_schema
from src.tests.helpers import user_row

_NONCANONICAL_RELATION_TYPES = [
    "SUBSCRIPTION",
    "Subscription",
    "BLACKLIST",
    "BlackList",
    "subscrïption",
    "subscriptión",
    "blácklist",
    "bläcklist",
    "subscription ",
    "blacklist ",
    "",
    "unknown",
]


@pytest.mark.parametrize("bad_value", _NONCANONICAL_RELATION_TYPES)
def test_relation_type_rejects_noncanonical_values_in_mysql(
    session: Session, add_user: Callable[[str], str], bad_value: str
) -> None:
    """AC-01: прямая вставка неканонических значений (регистр, диакритика,
    хвостовые пробелы, пустая и неизвестная строка) отклоняется MySQL CHECK
    для обеих таблиц связей, и ошибочная строка в БД не появляется.
    """
    add_user("reader")
    add_user("target")

    with pytest.raises((IntegrityError, OperationalError)), session.begin_nested():
        session.execute(
            text(
                "INSERT INTO user_relations (username, target_username, relation_type) "
                "VALUES ('reader', 'target', :rtype)"
            ),
            {"rtype": bad_value},
        )

    user_rows = session.execute(
        text("SELECT COUNT(*) FROM user_relations WHERE username = 'reader'")
    ).scalar_one()
    assert user_rows == 0

    with pytest.raises((IntegrityError, OperationalError)), session.begin_nested():
        session.execute(
            text(
                "INSERT INTO tag_relations (username, tag_name, relation_type) "
                "VALUES ('reader', 'games', :rtype)"
            ),
            {"rtype": bad_value},
        )

    tag_rows = session.execute(
        text("SELECT COUNT(*) FROM tag_relations WHERE username = 'reader'")
    ).scalar_one()
    assert tag_rows == 0


@pytest.mark.parametrize(
    "canonical_value",
    [RelationType.SUBSCRIPTION.value, RelationType.BLACKLIST.value],
)
def test_relation_type_accepts_canonical_values_in_mysql(
    session: Session, add_user: Callable[[str], str], canonical_value: str
) -> None:
    """AC-01: прямая вставка канонических значений `'subscription'` и
    `'blacklist'` успешно принимается обеими таблицами связей.
    """
    add_user("reader")
    add_user("target")

    session.execute(
        text(
            "INSERT INTO user_relations (username, target_username, relation_type) "
            "VALUES ('reader', 'target', :rtype)"
        ),
        {"rtype": canonical_value},
    )
    session.execute(
        text(
            "INSERT INTO tag_relations (username, tag_name, relation_type) "
            "VALUES ('reader', 'games', :rtype)"
        ),
        {"rtype": canonical_value},
    )
    session.flush()

    stored_user_type = session.execute(
        text(
            "SELECT relation_type FROM user_relations "
            "WHERE username = 'reader' AND target_username = 'target'"
        )
    ).scalar_one()
    stored_tag_type = session.execute(
        text(
            "SELECT relation_type FROM tag_relations "
            "WHERE username = 'reader' AND tag_name = 'games'"
        )
    ).scalar_one()
    assert stored_user_type == canonical_value
    assert stored_tag_type == canonical_value


def test_relation_columns_collation_preserves_ci_for_identifiers(
    session: Session,
) -> None:
    """Ограничение схемы: бинарная collation `utf8mb4_0900_bin` задаётся только
    на `relation_type`, а для `username`, `target_username` и `tag_name`
    сохраняется `utf8mb4_0900_ai_ci`.
    """
    rows = session.execute(
        text(
            "SELECT TABLE_NAME, COLUMN_NAME, COLLATION_NAME "
            "FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME IN ('user_relations', 'tag_relations')"
        )
    ).all()
    collations = {(str(row[0]), str(row[1])): str(row[2]) for row in rows}
    assert collations == {
        ("user_relations", "username"): "utf8mb4_0900_ai_ci",
        ("user_relations", "target_username"): "utf8mb4_0900_ai_ci",
        ("user_relations", "relation_type"): "utf8mb4_0900_bin",
        ("tag_relations", "username"): "utf8mb4_0900_ai_ci",
        ("tag_relations", "tag_name"): "utf8mb4_0900_ai_ci",
        ("tag_relations", "relation_type"): "utf8mb4_0900_bin",
    }


def test_canonical_relations_consistent_across_single_pair_and_feed_reads(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """AC-02: на штатных данных одиночные чтения (`get_sub_*`, `get_blacklist_*`),
    парные чтения (`get_user_relations`, `get_tag_relations`) и `article.feed_get`
    (`include_nonsub=True` и `False`) интерпретируют `relation_type` одинаково,
    включая переключение подписки и блокировки.
    """
    add_user("reader")
    add_user("author_sub")
    add_user("author_blk")
    add_user("author_neutral")

    art_sub_author = article.post(
        session,
        "Sub author",
        [{"type": "text", "content": "b"}],
        "author_sub",
        {"text": "p", "image": ""},
    )
    art_blk_author = article.post(
        session,
        "Blk author",
        [{"type": "text", "content": "b"}],
        "author_blk",
        {"text": "p", "image": ""},
    )
    assert not article.add_tags(session, ["tag_sub"], art_blk_author).is_error
    art_sub_tag = article.post(
        session,
        "Sub tag",
        [{"type": "text", "content": "b"}],
        "author_neutral",
        {"text": "p", "image": ""},
    )
    assert not article.add_tags(session, ["tag_sub"], art_sub_tag).is_error
    art_blk_tag = article.post(
        session,
        "Blk tag",
        [{"type": "text", "content": "b"}],
        "author_sub",
        {"text": "p", "image": ""},
    )
    assert not article.add_tags(session, ["tag_blk"], art_blk_tag).is_error
    art_other = article.post(
        session,
        "Other",
        [{"type": "text", "content": "b"}],
        "author_neutral",
        {"text": "p", "image": ""},
    )
    assert not article.add_tags(session, ["other"], art_other).is_error

    assert not user.sub_user(session, "reader", "author_sub").is_error
    assert not user.block_user(session, "reader", "author_blk").is_error
    assert not user.sub_tag(session, "reader", "tag_sub").is_error
    assert not user.block_tag(session, "reader", "tag_blk").is_error

    assert user.get_sub_user(session, "reader")[1] == ["author_sub"]
    assert user.get_blacklist_user(session, "reader")[1] == ["author_blk"]
    assert user.get_user_relations(session, "reader")[1] == (
        ["author_sub"],
        ["author_blk"],
    )

    assert user.get_sub_tag(session, "reader")[1] == ["tag_sub"]
    assert user.get_blacklist_tag(session, "reader")[1] == ["tag_blk"]
    assert user.get_tag_relations(session, "reader")[1] == (["tag_sub"], ["tag_blk"])

    feed_all, _, _ = article.feed_get(
        session=session,
        username="reader",
        limit=20,
        cursor=None,
        include_nonsub=True,
        sort_column="creation_date",
        sort_direction="descending",
        include={},
        exclude={},
    )
    feed_subs, _, _ = article.feed_get(
        session=session,
        username="reader",
        limit=20,
        cursor=None,
        include_nonsub=False,
        sort_column="creation_date",
        sort_direction="descending",
        include={},
        exclude={},
    )
    assert set(feed_all) == {art_sub_author, art_sub_tag, art_other}
    assert set(feed_subs) == {art_sub_author, art_sub_tag}

    # Переключаем связи местами и снова проверяем полную согласованность.
    assert not user.block_user(session, "reader", "author_sub").is_error
    assert not user.sub_user(session, "reader", "author_blk").is_error
    assert not user.block_tag(session, "reader", "tag_sub").is_error
    assert not user.sub_tag(session, "reader", "tag_blk").is_error

    assert user.get_sub_user(session, "reader")[1] == ["author_blk"]
    assert user.get_blacklist_user(session, "reader")[1] == ["author_sub"]
    assert user.get_user_relations(session, "reader")[1] == (
        ["author_blk"],
        ["author_sub"],
    )
    assert user.get_sub_tag(session, "reader")[1] == ["tag_blk"]
    assert user.get_blacklist_tag(session, "reader")[1] == ["tag_sub"]
    assert user.get_tag_relations(session, "reader")[1] == (["tag_blk"], ["tag_sub"])

    feed_all_swapped, _, _ = article.feed_get(
        session=session,
        username="reader",
        limit=20,
        cursor=None,
        include_nonsub=True,
        sort_column="creation_date",
        sort_direction="descending",
        include={},
        exclude={},
    )
    feed_subs_swapped, _, _ = article.feed_get(
        session=session,
        username="reader",
        limit=20,
        cursor=None,
        include_nonsub=False,
        sort_column="creation_date",
        sort_direction="descending",
        include={},
        exclude={},
    )
    # Теперь author_sub и tag_sub заблокированы: art_blk_author имеет tag_sub,
    # art_sub_tag имеет tag_sub, art_sub_author и art_blk_tag — от author_sub.
    assert set(feed_all_swapped) == {art_other}
    assert feed_subs_swapped == []


def test_legacy_ci_noncanonical_relation_row_consistent_across_readers(
    db_engine: Engine,
) -> None:
    """AC-02: в изолированной схеме с унаследованным `utf8mb4_0900_ai_ci`
    существующие неканонические записи (`'SUBSCRIPTION'`, `'subscrïption'`,
    `'BLACKLIST'`, `'blácklist'`) одинаково интерпретируются одиночными и
    парными чтениями связей и `article.feed_get` (`include_nonsub=True` и `False`).
    """
    try:
        with db_engine.begin() as conn:
            # Воспроизводим прежнюю схему без бинарного collation на relation_type.
            conn.execute(
                text(
                    "ALTER TABLE user_relations "
                    "MODIFY COLUMN relation_type VARCHAR(16) "
                    "COLLATE utf8mb4_0900_ai_ci NOT NULL"
                )
            )
            conn.execute(
                text(
                    "ALTER TABLE tag_relations "
                    "MODIFY COLUMN relation_type VARCHAR(16) "
                    "COLLATE utf8mb4_0900_ai_ci NOT NULL"
                )
            )

        with Session(db_engine) as s:
            s.add_all(
                [
                    user_row("reader"),
                    user_row("author_sub_upper"),
                    user_row("author_sub_diacritic"),
                    user_row("author_blk_upper"),
                    user_row("author_blk_diacritic"),
                    user_row("author_neutral"),
                ]
            )
            s.flush()

            # Вставляем неканонические значения, допустимые на старой CI-схеме.
            for target_user, raw_type in [
                ("author_sub_upper", "SUBSCRIPTION"),
                ("author_sub_diacritic", "subscrïption"),
                ("author_blk_upper", "BLACKLIST"),
                ("author_blk_diacritic", "blácklist"),
            ]:
                s.execute(
                    text(
                        "INSERT INTO user_relations "
                        "(username, target_username, relation_type) "
                        "VALUES ('reader', :target, :rtype)"
                    ),
                    {"target": target_user, "rtype": raw_type},
                )

            for tag_name, raw_type in [
                ("tag_sub_upper", "SUBSCRIPTION"),
                ("tag_sub_diacritic", "subscrïption"),
                ("tag_blk_upper", "BLACKLIST"),
                ("tag_blk_diacritic", "blácklist"),
            ]:
                s.execute(
                    text(
                        "INSERT INTO tag_relations "
                        "(username, tag_name, relation_type) "
                        "VALUES ('reader', :tag, :rtype)"
                    ),
                    {"tag": tag_name, "rtype": raw_type},
                )
            s.flush()

            art_sub_author = article.post(
                s,
                "Sub upper",
                [{"type": "text", "content": "b"}],
                "author_sub_upper",
                {"text": "p", "image": ""},
            )
            art_sub_author_diacritic = article.post(
                s,
                "Sub diacritic",
                [{"type": "text", "content": "b"}],
                "author_sub_diacritic",
                {"text": "p", "image": ""},
            )
            art_blk_author = article.post(
                s,
                "Blk upper",
                [{"type": "text", "content": "b"}],
                "author_blk_upper",
                {"text": "p", "image": ""},
            )
            assert not article.add_tags(s, ["tag_sub_upper"], art_blk_author).is_error
            art_blk_author_diacritic = article.post(
                s,
                "Blk diacritic",
                [{"type": "text", "content": "b"}],
                "author_blk_diacritic",
                {"text": "p", "image": ""},
            )
            art_sub_tag = article.post(
                s,
                "Sub tag upper",
                [{"type": "text", "content": "b"}],
                "author_neutral",
                {"text": "p", "image": ""},
            )
            assert not article.add_tags(s, ["tag_sub_upper"], art_sub_tag).is_error
            art_sub_tag_diacritic = article.post(
                s,
                "Sub tag diacritic",
                [{"type": "text", "content": "b"}],
                "author_neutral",
                {"text": "p", "image": ""},
            )
            assert not article.add_tags(
                s, ["tag_sub_diacritic"], art_sub_tag_diacritic
            ).is_error
            art_blk_tag = article.post(
                s,
                "Blk tag upper",
                [{"type": "text", "content": "b"}],
                "author_sub_upper",
                {"text": "p", "image": ""},
            )
            assert not article.add_tags(s, ["tag_blk_upper"], art_blk_tag).is_error
            art_blk_tag_diacritic = article.post(
                s,
                "Blk tag diacritic",
                [{"type": "text", "content": "b"}],
                "author_sub_diacritic",
                {"text": "p", "image": ""},
            )
            assert not article.add_tags(
                s, ["tag_blk_diacritic"], art_blk_tag_diacritic
            ).is_error
            art_other = article.post(
                s,
                "Other",
                [{"type": "text", "content": "b"}],
                "author_neutral",
                {"text": "p", "image": ""},
            )
            assert not article.add_tags(s, ["other_tag"], art_other).is_error

            expected_sub_users = ["author_sub_diacritic", "author_sub_upper"]
            expected_blk_users = ["author_blk_diacritic", "author_blk_upper"]
            expected_sub_tags = ["tag_sub_diacritic", "tag_sub_upper"]
            expected_blk_tags = ["tag_blk_diacritic", "tag_blk_upper"]

            # Одиночные и парные чтения пользователей совпадают.
            single_sub_users = user.get_sub_user(s, "reader")[1]
            single_blk_users = user.get_blacklist_user(s, "reader")[1]
            pair_users = user.get_user_relations(s, "reader")[1]
            assert single_sub_users is not None
            assert single_blk_users is not None
            assert pair_users is not None
            assert sorted(single_sub_users) == expected_sub_users
            assert sorted(single_blk_users) == expected_blk_users
            assert sorted(pair_users[0]) == expected_sub_users
            assert sorted(pair_users[1]) == expected_blk_users

            # Одиночные и парные чтения тегов совпадают.
            single_sub_tags = user.get_sub_tag(s, "reader")[1]
            single_blk_tags = user.get_blacklist_tag(s, "reader")[1]
            pair_tags = user.get_tag_relations(s, "reader")[1]
            assert single_sub_tags is not None
            assert single_blk_tags is not None
            assert pair_tags is not None
            assert sorted(single_sub_tags) == expected_sub_tags
            assert sorted(single_blk_tags) == expected_blk_tags
            assert sorted(pair_tags[0]) == expected_sub_tags
            assert sorted(pair_tags[1]) == expected_blk_tags

            # Лента в обоих режимах одинаково применяет чёрный список и подписки.
            feed_all, _, _ = article.feed_get(
                session=s,
                username="reader",
                limit=20,
                cursor=None,
                include_nonsub=True,
                sort_column="creation_date",
                sort_direction="descending",
                include={},
                exclude={},
            )
            feed_subs, _, _ = article.feed_get(
                session=s,
                username="reader",
                limit=20,
                cursor=None,
                include_nonsub=False,
                sort_column="creation_date",
                sort_direction="descending",
                include={},
                exclude={},
            )
            expected_subscribed_articles = {
                art_sub_author,
                art_sub_author_diacritic,
                art_sub_tag,
                art_sub_tag_diacritic,
            }
            blocked_articles = {
                art_blk_author,
                art_blk_author_diacritic,
                art_blk_tag,
                art_blk_tag_diacritic,
            }
            assert set(feed_all) == expected_subscribed_articles | {art_other}
            assert set(feed_subs) == expected_subscribed_articles
            assert set(feed_all).isdisjoint(blocked_articles)
            assert set(feed_subs).isdisjoint(blocked_articles)
    finally:
        reset_test_schema(db_engine)
