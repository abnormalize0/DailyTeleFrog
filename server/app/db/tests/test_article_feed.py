"""
Компактные unit-тесты `app/db/article_feed.py` и `article.feed_get` на реальной
MySQL: кодирование/декодирование курсоров (включая все инварианты и негативные
кейсы), окна `popular` (`day`/`week`/`month`/`year`/`all`), `new` и `personal`,
фильтры и keyset-пагинация.
"""

import base64
from collections.abc import Callable
import json
import time

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import article, article_feed, user


def _raw_cursor(payload: object) -> str:
    return (
        base64.urlsafe_b64encode(json.dumps(payload).encode("ascii"))
        .decode("ascii")
        .rstrip("=")
    )


def test_cursor_encode_decode_invariants_and_errors() -> None:
    # Валидные курсоры всех видов лент и периодов.
    c_new = article_feed.FeedCursor(feed="new", sort_value=1000, article_id=5)
    assert article_feed.decode_cursor(article_feed.encode_cursor(c_new), "new") == c_new

    c_pop = article_feed.FeedCursor(
        feed="popular", sort_value=10, article_id=2, period="week", window_start=999
    )
    assert (
        article_feed.decode_cursor(
            article_feed.encode_cursor(c_pop), "popular", period="week"
        )
        == c_pop
    )

    c_all = article_feed.FeedCursor(
        feed="popular", sort_value=-3, article_id=1, period="all", window_start=None
    )
    assert (
        article_feed.decode_cursor(
            article_feed.encode_cursor(c_all), "popular", period="all"
        )
        == c_all
    )

    # Несогласованные FeedCursor при encode_cursor.
    for bad_cursor in (
        article_feed.FeedCursor(feed="popular", sort_value=0, article_id=1),
        article_feed.FeedCursor(
            feed="popular", sort_value=0, article_id=1, period="week", window_start=None
        ),
        article_feed.FeedCursor(
            feed="popular", sort_value=0, article_id=1, period="all", window_start=100
        ),
        article_feed.FeedCursor(
            feed="new", sort_value=0, article_id=1, period="week", window_start=100
        ),
    ):
        with pytest.raises(ValueError):
            article_feed.encode_cursor(bad_cursor)

    # Неверная сигнатура decode_cursor (period не соответствует feed).
    with pytest.raises(ValueError, match="period"):
        article_feed.decode_cursor("abc", "popular", period=None)
    with pytest.raises(ValueError, match="period"):
        article_feed.decode_cursor("abc", "new", period="day")

    # Битые и несоответствующие курсоры.
    for raw in (
        "",
        "not-valid-base64!!!",
        _raw_cursor([1, 2, 3]),
        _raw_cursor({"f": "unknown", "v": 1, "id": 1}),
        _raw_cursor({"f": "new", "v": True, "id": 1}),
        _raw_cursor({"f": "new", "v": 1, "id": 0}),
        _raw_cursor({"f": "new", "v": 1, "id": 1, "extra": 1}),
        _raw_cursor({"f": "popular", "p": "decade", "w": 1, "v": 1, "id": 1}),
        _raw_cursor({"f": "popular", "p": "all", "w": 1, "v": 1, "id": 1}),
        _raw_cursor({"f": "popular", "p": "day", "w": None, "v": 1, "id": 1}),
        _raw_cursor({"f": "popular", "p": "day", "w": True, "v": 1, "id": 1}),
    ):
        with pytest.raises(ValueError, match="invalid cursor"):
            article_feed.decode_cursor(raw, "new")

    # Кросс-ленточный и кросс-периодный курсор -> ValueError о несоответствии.
    with pytest.raises(ValueError, match="does not match"):
        article_feed.decode_cursor(article_feed.encode_cursor(c_new), "personal")
    with pytest.raises(ValueError, match="does not match"):
        article_feed.decode_cursor(
            article_feed.encode_cursor(c_pop), "popular", period="day"
        )


def test_feed_get_popular_new_personal_filters_and_pagination(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("a1")
    add_user("a2")
    add_user("reader")
    add_user("voter")

    now_ms = round(time.time() * 1000)
    ids: list[int] = []
    for idx, (author_name, tag_list, age_days) in enumerate(
        (
            ("a1", ["rpg", "indie"], 0),
            ("a1", ["rpg"], 2),
            ("a2", ["news"], 10),
            ("a2", ["rpg", "blocked_tag"], 0),
        )
    ):
        aid = article.post(
            session,
            f"Art {idx}",
            [{"type": "text", "content": "b"}],
            author_name,
            {"text": "p", "image": ""},
        )
        assert not article.add_tags(session, tag_list, aid).is_error
        session.execute(
            text("UPDATE articles SET creation_date = :ts WHERE id = :aid"),
            {"ts": now_ms - age_days * 86_400_000 - idx * 1000, "aid": aid},
        )
        ids.append(aid)
    session.flush()

    assert not article.like(session, ids[1], "voter").is_error
    assert not article.dislike(session, ids[0], "voter").is_error

    # Popular: period="week" исключает 10-дневную статью; upper_rating фильтрует.
    pop_ids, _, _ = article.feed_get(
        session, None, 10, None, "popular", {}, {}, period="week", upper_rating=0
    )
    assert ids[1] not in pop_ids and ids[2] not in pop_ids and ids[0] in pop_ids

    # Popular: period="all" включает старую статью и пагинирует с cursor без дублей.
    page1_ids, next_cur, has_more = article.feed_get(
        session, None, 2, None, "popular", {}, {}, period="all"
    )
    assert has_more is True and next_cur is not None
    cur1 = article_feed.decode_cursor(next_cur, "popular", period="all")
    page2_ids, _, has_more2 = article.feed_get(
        session, None, 10, cur1, "popular", {}, {}, period="all"
    )
    assert has_more2 is False
    assert page1_ids + page2_ids == [ids[1], ids[3], ids[2], ids[0]]

    # Personal: приоритет ЧС над подписками и пустая лента без подписок.
    empty_ids, _, _ = article.feed_get(session, "reader", 10, None, "personal", {}, {})
    assert empty_ids == []

    assert not user.sub_user(session, "reader", "a1").is_error
    assert not user.sub_tag(session, "reader", "rpg").is_error
    assert not user.block_tag(session, "reader", "blocked_tag").is_error
    personal_ids, _, _ = article.feed_get(
        session,
        "reader",
        10,
        None,
        "personal",
        {"tags": ["rpg", "RPG"]},
        {"authors": ["a2"]},
    )
    assert personal_ids == [ids[0], ids[1]]
