"""
Контрактные тесты канонических значений `reaction_type` (`article_reactions`,
`comment_reactions`) и `relation_type` (`user_relations`, `tag_relations`) в MySQL:
бинарная collation `utf8mb4_0900_bin` и `CHECK`, сохранение `utf8mb4_0900_ai_ci`
для идентификаторов, согласованность одиночных/парных/пакетных чтений и
совместимость с унаследованной CI-схемой.
Спецификация: `REQ-SYS-009`, `REQ-ART-009`, `REQ-CMT-006`, `REQ-USR-007`,
`REQ-USR-008`, `decisions/0021`, `decisions/0026`.
"""

from collections.abc import Callable

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from src.db import article, comment, user
from src.db.scheme.base import ReactionType, RelationType
from src.tests.db_guard import reset_test_schema
from src.tests.helpers import user_row

_BAD_REACTIONS = (
    "LIKE",
    "Like",
    "DISLIKE",
    "DisLike",
    "lïke",
    "liké",
    "dïslike",
    "like ",
    "dislike ",
    "invalid",
    "",
)
_BAD_RELATIONS = (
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
)


def test_enum_columns_enforce_binary_check_and_preserve_ci_identifiers(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """REQ-SYS-009: бинарная `utf8mb4_0900_bin` и CHECK отклоняют неканонические
    варианты в таблицах реакций и связей, сохраняя `utf8mb4_0900_ai_ci` для ID.
    """
    rows = session.execute(
        text(
            "SELECT TABLE_NAME, COLUMN_NAME, COLLATION_NAME "
            "FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME IN ('user_relations', 'tag_relations')"
        )
    ).all()
    assert {(str(r[0]), str(r[1])): str(r[2]) for r in rows} == {
        ("user_relations", "username"): "utf8mb4_0900_ai_ci",
        ("user_relations", "target_username"): "utf8mb4_0900_ai_ci",
        ("user_relations", "relation_type"): "utf8mb4_0900_bin",
        ("tag_relations", "username"): "utf8mb4_0900_ai_ci",
        ("tag_relations", "tag_name"): "utf8mb4_0900_ai_ci",
        ("tag_relations", "relation_type"): "utf8mb4_0900_bin",
    }

    add_user("author")
    add_user("reader")
    aid = article.post(
        session,
        "T",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, cid = comment.add(session, aid, -1, "hi", "author")
    assert cid is not None

    for bad in _BAD_REACTIONS:
        for sql, params in (
            (
                "INSERT INTO article_reactions (article_id, username, reaction_type) "
                "VALUES (:id, 'reader', :v)",
                {"id": aid, "v": bad},
            ),
            (
                "INSERT INTO comment_reactions (comment_id, username, reaction_type) "
                "VALUES (:id, 'reader', :v)",
                {"id": cid, "v": bad},
            ),
        ):
            with (
                pytest.raises((IntegrityError, OperationalError)),
                session.begin_nested(),
            ):
                session.execute(text(sql), params)

    for bad in _BAD_RELATIONS:
        for sql in (
            "INSERT INTO user_relations (username, target_username, relation_type) "
            "VALUES ('reader', 'author', :v)",
            "INSERT INTO tag_relations (username, tag_name, relation_type) "
            "VALUES ('reader', 'games', :v)",
        ):
            with (
                pytest.raises((IntegrityError, OperationalError)),
                session.begin_nested(),
            ):
                session.execute(text(sql), {"v": bad})

    # Канонические значения принимаются во всех 4 таблицах.
    for val in (ReactionType.LIKE.value, ReactionType.DISLIKE.value):
        with session.begin_nested():
            session.execute(
                text(
                    "INSERT INTO article_reactions "
                    "(article_id, username, reaction_type) "
                    "VALUES (:id, 'reader', :v)"
                ),
                {"id": aid, "v": val},
            )
            session.execute(
                text(
                    "INSERT INTO comment_reactions "
                    "(comment_id, username, reaction_type) "
                    "VALUES (:id, 'reader', :v)"
                ),
                {"id": cid, "v": val},
            )
            session.execute(text("DELETE FROM article_reactions"))
            session.execute(text("DELETE FROM comment_reactions"))
    for val in (RelationType.SUBSCRIPTION.value, RelationType.BLACKLIST.value):
        with session.begin_nested():
            session.execute(
                text(
                    "INSERT INTO user_relations "
                    "(username, target_username, relation_type) "
                    "VALUES ('reader', 'author', :v)"
                ),
                {"v": val},
            )
            session.execute(
                text(
                    "INSERT INTO tag_relations (username, tag_name, relation_type) "
                    "VALUES ('reader', 'games', :v)"
                ),
                {"v": val},
            )
            session.execute(text("DELETE FROM user_relations"))
            session.execute(text("DELETE FROM tag_relations"))


def test_canonical_reactions_and_relations_consistent_across_readers(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Единообразие интерпретации реакций и связей во всех одиночных, парных и
    пакетных чтениях (`feed_get`, `previews_by_ids`, `from_article`, `get_rating`).
    """
    for u in ("author_sub", "author_blk", "author_other", "reader"):
        add_user(u)
    aid = article.post(
        session,
        "Sub",
        [{"type": "text", "content": "b"}],
        "author_sub",
        {"text": "p", "image": ""},
    )
    assert not article.add_tags(session, ["tag_sub"], aid).is_error
    aid_blk = article.post(
        session,
        "Blk",
        [{"type": "text", "content": "b"}],
        "author_blk",
        {"text": "p", "image": ""},
    )
    assert not article.add_tags(session, ["tag_sub"], aid_blk).is_error
    aid_blk_tag = article.post(
        session,
        "BlkTag",
        [{"type": "text", "content": "b"}],
        "author_sub",
        {"text": "p", "image": ""},
    )
    assert not article.add_tags(session, ["tag_blk"], aid_blk_tag).is_error
    _, cid = comment.add(session, aid, -1, "hello", "author_sub")
    assert cid is not None

    # Реакции: переключение like -> dislike согласовано во всех чтениях.
    for kind, likes, dislikes, rating, liked, disliked in (
        (ReactionType.LIKE, 1, 0, 1, True, False),
        (ReactionType.DISLIKE, 0, 1, -1, False, True),
    ):
        if kind is ReactionType.LIKE:
            assert not article.like(session, aid, "reader").is_error
            assert not comment.like(session, cid, "reader").is_error
        else:
            assert not article.dislike(session, aid, "reader").is_error
            assert not comment.dislike(session, cid, "reader").is_error
        assert article.reaction_counts(session, aid)[1] == (likes, dislikes)
        assert article.user_reaction(session, aid, "reader")[1] == (liked, disliked)
        prev = article.previews_by_ids(session, [aid], "reader")[aid]
        assert (prev["likes"], prev["dislikes"], prev["rating"]) == (
            likes,
            dislikes,
            rating,
        )
        assert (prev["is_liked"], prev["is_disliked"]) == (liked, disliked)
        assert comment.reaction_counts(session, cid)[1] == (likes, dislikes)
        assert comment.user_reaction(session, cid, "reader")[1] == (liked, disliked)
        _, tree = comment.from_article(session, aid, "reader")
        assert tree is not None and tree[0]["rating"] == rating
        assert user.get_rating(session, "author_sub")[1] == rating * 2

    # Переключение subscription <-> blacklist согласовано в одиночных, парных и лентах.
    assert not user.sub_user(session, "reader", "author_sub").is_error
    assert not user.block_user(session, "reader", "author_blk").is_error
    assert not user.sub_tag(session, "reader", "tag_sub").is_error
    assert not user.block_tag(session, "reader", "tag_blk").is_error
    assert user.get_user_relations(session, "reader")[1] == (
        ["author_sub"],
        ["author_blk"],
    )
    assert user.get_tag_relations(session, "reader")[1] == (["tag_sub"], ["tag_blk"])
    assert article.feed_get(session, "reader", 20, None, "personal", {}, {})[0] == [aid]

    assert not user.block_user(session, "reader", "author_sub").is_error
    assert not user.sub_user(session, "reader", "author_blk").is_error
    assert not user.block_tag(session, "reader", "tag_sub").is_error
    assert not user.sub_tag(session, "reader", "tag_blk").is_error
    assert article.feed_get(session, "reader", 20, None, "personal", {}, {})[0] == []


def test_legacy_ci_noncanonical_rows_consistent_across_readers(
    db_engine: Engine,
) -> None:
    """На унаследованной CI-схеме (`utf8mb4_0900_ai_ci`) неканонические записи
    реакций и связей одинаково интерпретируются SQL-агрегатами и Python-проекциями.
    """
    try:
        with db_engine.begin() as conn:
            for table_name, col_name in (
                ("article_reactions", "reaction_type"),
                ("comment_reactions", "reaction_type"),
                ("user_relations", "relation_type"),
                ("tag_relations", "relation_type"),
            ):
                conn.execute(
                    text(
                        f"ALTER TABLE {table_name} MODIFY COLUMN {col_name} "
                        "VARCHAR(16) COLLATE utf8mb4_0900_ai_ci NOT NULL"
                    )
                )

        with Session(db_engine) as s:
            s.add_all(
                [user_row(u) for u in ("author", "r1", "r2", "r3", "a_sub", "a_blk")]
            )
            s.flush()
            aid = article.post(
                s,
                "T",
                [{"type": "text", "content": "b"}],
                "author",
                {"text": "p", "image": ""},
            )
            _, cid = comment.add(s, aid, -1, "hello", "author")
            assert cid is not None
            for reader, raw_type in (("r1", "LIKE"), ("r2", "lïke"), ("r3", "DISLIKE")):
                s.execute(
                    text(
                        "INSERT INTO article_reactions "
                        "(article_id, username, reaction_type) "
                        "VALUES (:id, :u, :t)"
                    ),
                    {"id": aid, "u": reader, "t": raw_type},
                )
                s.execute(
                    text(
                        "INSERT INTO comment_reactions "
                        "(comment_id, username, reaction_type) "
                        "VALUES (:id, :u, :t)"
                    ),
                    {"id": cid, "u": reader, "t": raw_type},
                )
            s.execute(
                text(
                    "INSERT INTO user_relations "
                    "(username, target_username, relation_type) "
                    "VALUES ('r1', 'a_sub', 'subscrïption'), "
                    "('r1', 'a_blk', 'BLACKLIST')"
                )
            )
            s.execute(
                text(
                    "INSERT INTO tag_relations (username, tag_name, relation_type) "
                    "VALUES ('r1', 't_sub', 'SUBSCRIPTION'), "
                    "('r1', 't_blk', 'blácklist')"
                )
            )
            s.flush()

            assert article.reaction_counts(s, aid)[1] == (2, 1)
            assert article.user_reaction(s, aid, "r2")[1] == (True, False)
            prev = article.previews_by_ids(s, [aid], "r2")[aid]
            assert (prev["likes"], prev["dislikes"], prev["rating"]) == (2, 1, 1)
            assert (prev["is_liked"], prev["is_disliked"]) == (True, False)

            assert comment.reaction_counts(s, cid)[1] == (2, 1)
            assert comment.user_reaction(s, cid, "r3")[1] == (False, True)
            _, cmt_data = comment.get(s, cid, "r3")
            assert cmt_data is not None
            assert (cmt_data["likes"], cmt_data["dislikes"], cmt_data["rating"]) == (
                2,
                1,
                1,
            )
            assert (cmt_data["is_liked"], cmt_data["is_disliked"]) == (False, True)
            _, tree = comment.from_article(s, aid, "r3")
            assert tree is not None and tree[0]["rating"] == 1
            assert (tree[0]["is_liked"], tree[0]["is_disliked"]) == (False, True)

            assert user.get_rating(s, "author")[1] == 2
            assert user.get_user_relations(s, "r1")[1] == (["a_sub"], ["a_blk"])
            assert user.get_tag_relations(s, "r1")[1] == (["t_sub"], ["t_blk"])
            # Проверка personal feed по унаследованным неканоническим связям.
            aid_sub = article.post(
                s,
                "Sub",
                [{"type": "text", "content": "b"}],
                "a_sub",
                {"text": "p", "image": ""},
            )
            aid_blk = article.post(
                s,
                "Blk",
                [{"type": "text", "content": "b"}],
                "a_blk",
                {"text": "p", "image": ""},
            )
            assert not article.add_tags(s, ["t_sub"], aid_blk).is_error
            assert article.feed_get(s, "r1", 20, None, "personal", {}, {})[0] == [
                aid_sub
            ]
    finally:
        reset_test_schema(db_engine)
