"""
Тесты канонических значений `reaction_type` в MySQL (`article_reactions`,
`comment_reactions`): запрет неканонических вариантов (регистр, диакритика,
хвостовые пробелы, неизвестные строки), согласованность одиночных и пакетных
чтений, а также согласованное поведение на унаследованной CI-схеме с
неканонической записью (задача 0133 / AUD-015).
"""

from collections.abc import Callable

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from src.db import article, comment, user
from src.db.scheme.base import ReactionType
from src.tests.db_guard import reset_test_schema
from src.tests.helpers import user_row

_NONCANONICAL_REACTION_TYPES = [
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
]


@pytest.mark.parametrize("bad_value", _NONCANONICAL_REACTION_TYPES)
def test_reaction_type_rejects_noncanonical_values_in_mysql(
    session: Session, add_user: Callable[[str], str], bad_value: str
) -> None:
    """AC-01: прямая вставка неканонических значений (регистр, диакритика,
    хвостовые пробелы, неизвестная строка) отклоняется MySQL CHECK для обеих
    таблиц реакций, и ошибочная строка в БД не появляется.
    """
    add_user("author")
    add_user("reader")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "hello", "author")
    assert comment_id is not None

    with pytest.raises((IntegrityError, OperationalError)), session.begin_nested():
        session.execute(
            text(
                "INSERT INTO article_reactions (article_id, username, reaction_type) "
                "VALUES (:aid, 'reader', :rtype)"
            ),
            {"aid": article_id, "rtype": bad_value},
        )

    article_rows = session.execute(
        text("SELECT COUNT(*) FROM article_reactions WHERE article_id = :aid"),
        {"aid": article_id},
    ).scalar_one()
    assert article_rows == 0

    with pytest.raises((IntegrityError, OperationalError)), session.begin_nested():
        session.execute(
            text(
                "INSERT INTO comment_reactions (comment_id, username, reaction_type) "
                "VALUES (:cid, 'reader', :rtype)"
            ),
            {"cid": comment_id, "rtype": bad_value},
        )

    comment_rows = session.execute(
        text("SELECT COUNT(*) FROM comment_reactions WHERE comment_id = :cid"),
        {"cid": comment_id},
    ).scalar_one()
    assert comment_rows == 0


@pytest.mark.parametrize(
    "canonical_value", [ReactionType.LIKE.value, ReactionType.DISLIKE.value]
)
def test_reaction_type_accepts_canonical_values_in_mysql(
    session: Session, add_user: Callable[[str], str], canonical_value: str
) -> None:
    """AC-01: прямая вставка канонических значений `'like'` и `'dislike'`
    успешно принимается обеими таблицами реакций.
    """
    add_user("author")
    add_user("reader")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "hello", "author")
    assert comment_id is not None

    session.execute(
        text(
            "INSERT INTO article_reactions (article_id, username, reaction_type) "
            "VALUES (:aid, 'reader', :rtype)"
        ),
        {"aid": article_id, "rtype": canonical_value},
    )
    session.execute(
        text(
            "INSERT INTO comment_reactions (comment_id, username, reaction_type) "
            "VALUES (:cid, 'reader', :rtype)"
        ),
        {"cid": comment_id, "rtype": canonical_value},
    )
    session.flush()

    stored_article_type = session.execute(
        text(
            "SELECT reaction_type FROM article_reactions "
            "WHERE article_id = :aid AND username = 'reader'"
        ),
        {"aid": article_id},
    ).scalar_one()
    stored_comment_type = session.execute(
        text(
            "SELECT reaction_type FROM comment_reactions "
            "WHERE comment_id = :cid AND username = 'reader'"
        ),
        {"cid": comment_id},
    ).scalar_one()
    assert stored_article_type == canonical_value
    assert stored_comment_type == canonical_value


def test_canonical_reactions_consistent_across_single_and_batch_reads(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """AC-02: при поочерёдной записи `like` и `dislike` SQL-подсчёты и
    персональные флаги совпадают в ленте, одиночных чтениях статьи/комментария
    и дереве комментариев.
    """
    add_user("author")
    add_user("reader")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "hello", "author")
    assert comment_id is not None

    steps = [
        (ReactionType.LIKE, 1, 0, 1, True, False),
        (ReactionType.DISLIKE, 0, 1, -1, False, True),
    ]
    for target, exp_likes, exp_dislikes, exp_rating, exp_liked, exp_disliked in steps:
        if target is ReactionType.LIKE:
            assert not article.like(session, article_id, "reader").is_error
            assert not comment.like(session, comment_id, "reader").is_error
        else:
            assert not article.dislike(session, article_id, "reader").is_error
            assert not comment.dislike(session, comment_id, "reader").is_error

        # Статья: одиночные чтения, пакетное превью и фильтрация ленты по рейтингу.
        _, art_counts = article.reaction_counts(session, article_id)
        assert art_counts == (exp_likes, exp_dislikes)
        assert article.is_liked(session, article_id, "reader")[1] is exp_liked
        assert article.is_disliked(session, article_id, "reader")[1] is exp_disliked
        assert article.user_reaction(session, article_id, "reader")[1] == (
            exp_liked,
            exp_disliked,
        )

        previews = article.previews_by_ids(session, [article_id], "reader")
        art_preview = previews[article_id]
        assert art_preview["likes"] == exp_likes
        assert art_preview["dislikes"] == exp_dislikes
        assert art_preview["rating"] == exp_rating
        assert art_preview["is_liked"] is exp_liked
        assert art_preview["is_disliked"] is exp_disliked

        feed_ids, _, _ = article.feed_get(
            session=session,
            username="reader",
            limit=10,
            cursor=None,
            include_nonsub=True,
            sort_column="rating",
            sort_direction="descending",
            include={},
            exclude={},
            lower_rating=exp_rating,
            upper_rating=exp_rating,
        )
        assert feed_ids == [article_id]

        # Комментарий: одиночные чтения, ресурс comment.get и дерево from_article.
        _, com_counts = comment.reaction_counts(session, comment_id)
        assert com_counts == (exp_likes, exp_dislikes)
        assert comment.is_liked(session, comment_id, "reader")[1] is exp_liked
        assert comment.is_disliked(session, comment_id, "reader")[1] is exp_disliked
        assert comment.user_reaction(session, comment_id, "reader")[1] == (
            exp_liked,
            exp_disliked,
        )

        status_get, com_data = comment.get(session, comment_id, "reader")
        assert not status_get.is_error
        assert com_data is not None
        assert com_data["likes"] == exp_likes
        assert com_data["dislikes"] == exp_dislikes
        assert com_data["rating"] == exp_rating
        assert com_data["is_liked"] is exp_liked
        assert com_data["is_disliked"] is exp_disliked

        status_tree, tree = comment.from_article(session, article_id, "reader")
        assert not status_tree.is_error
        assert tree is not None
        node = tree[0]
        assert node["likes"] == exp_likes
        assert node["dislikes"] == exp_dislikes
        assert node["rating"] == exp_rating
        assert node["is_liked"] is exp_liked
        assert node["is_disliked"] is exp_disliked

        # Рейтинг автора складывается из статьи и комментария.
        status_rating, author_rating = user.get_rating(session, "author")
        assert not status_rating.is_error
        assert author_rating == exp_rating * 2


def test_legacy_ci_noncanonical_reaction_row_consistent_across_readers(
    db_engine: Engine,
) -> None:
    """AC-02: в изолированной схеме с унаследованным `utf8mb4_0900_ai_ci`
    существующая неканоническая запись (`'LIKE'`, `'lïke'`, `'DISLIKE'`)
    одинаково интерпретируется всеми SQL-агрегатами и Python-проекциями.
    """
    try:
        with db_engine.begin() as conn:
            # Воспроизводим прежнюю схему без бинарного collation на reaction_type.
            conn.execute(
                text(
                    "ALTER TABLE article_reactions "
                    "MODIFY COLUMN reaction_type VARCHAR(16) "
                    "COLLATE utf8mb4_0900_ai_ci NOT NULL"
                )
            )
            conn.execute(
                text(
                    "ALTER TABLE comment_reactions "
                    "MODIFY COLUMN reaction_type VARCHAR(16) "
                    "COLLATE utf8mb4_0900_ai_ci NOT NULL"
                )
            )

        with Session(db_engine) as s:
            s.add_all(
                [
                    user_row("author"),
                    user_row("reader1"),
                    user_row("reader2"),
                    user_row("reader3"),
                ]
            )
            s.flush()
            article_id = article.post(
                s,
                "Title",
                [{"type": "text", "content": "b"}],
                "author",
                {"text": "p", "image": ""},
            )
            _, comment_id = comment.add(s, article_id, -1, "hello", "author")
            assert comment_id is not None

            # Вставляем неканонические значения, допустимые на старой CI-схеме.
            for reader, raw_type in [
                ("reader1", "LIKE"),
                ("reader2", "lïke"),
                ("reader3", "DISLIKE"),
            ]:
                s.execute(
                    text(
                        "INSERT INTO article_reactions "
                        "(article_id, username, reaction_type) "
                        "VALUES (:aid, :u, :rtype)"
                    ),
                    {"aid": article_id, "u": reader, "rtype": raw_type},
                )
                s.execute(
                    text(
                        "INSERT INTO comment_reactions "
                        "(comment_id, username, reaction_type) "
                        "VALUES (:cid, :u, :rtype)"
                    ),
                    {"cid": comment_id, "u": reader, "rtype": raw_type},
                )
            s.flush()

            # Статья: 2 лайка ('LIKE', 'lïke'), 1 дизлайк ('DISLIKE'), rating = 1.
            assert article.reaction_counts(s, article_id)[1] == (2, 1)
            assert article.user_reaction(s, article_id, "reader1")[1] == (True, False)
            assert article.user_reaction(s, article_id, "reader2")[1] == (True, False)
            assert article.user_reaction(s, article_id, "reader3")[1] == (False, True)

            preview_r1 = article.previews_by_ids(s, [article_id], "reader1")[article_id]
            assert preview_r1["likes"] == 2
            assert preview_r1["dislikes"] == 1
            assert preview_r1["rating"] == 1
            assert preview_r1["is_liked"] is True
            assert preview_r1["is_disliked"] is False

            preview_r2 = article.previews_by_ids(s, [article_id], "reader2")[article_id]
            assert preview_r2["is_liked"] is True
            assert preview_r2["is_disliked"] is False

            preview_r3 = article.previews_by_ids(s, [article_id], "reader3")[article_id]
            assert preview_r3["is_liked"] is False
            assert preview_r3["is_disliked"] is True

            # Комментарий: те же 2 лайка, 1 дизлайк, rating = 1.
            assert comment.reaction_counts(s, comment_id)[1] == (2, 1)
            assert comment.user_reaction(s, comment_id, "reader1")[1] == (True, False)
            assert comment.user_reaction(s, comment_id, "reader2")[1] == (True, False)
            assert comment.user_reaction(s, comment_id, "reader3")[1] == (False, True)

            _, com_r1 = comment.get(s, comment_id, "reader1")
            assert com_r1 is not None
            assert com_r1["likes"] == 2
            assert com_r1["dislikes"] == 1
            assert com_r1["rating"] == 1
            assert com_r1["is_liked"] is True
            assert com_r1["is_disliked"] is False

            _, tree_r1 = comment.from_article(s, article_id, "reader1")
            assert tree_r1 is not None
            assert tree_r1[0]["likes"] == 2
            assert tree_r1[0]["dislikes"] == 1
            assert tree_r1[0]["rating"] == 1
            assert tree_r1[0]["is_liked"] is True
            assert tree_r1[0]["is_disliked"] is False

            _, tree_r2 = comment.from_article(s, article_id, "reader2")
            assert tree_r2 is not None
            assert tree_r2[0]["is_liked"] is True
            assert tree_r2[0]["is_disliked"] is False

            _, tree_r3 = comment.from_article(s, article_id, "reader3")
            assert tree_r3 is not None
            assert tree_r3[0]["is_liked"] is False
            assert tree_r3[0]["is_disliked"] is True

            # Рейтинг автора: 1 (статья) + 1 (комментарий) = 2.
            _, author_rating = user.get_rating(s, "author")
            assert author_rating == 2
    finally:
        reset_test_schema(db_engine)
