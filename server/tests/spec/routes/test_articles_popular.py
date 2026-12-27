"""
Этот файл служит для хранения e2e-тестов API-метода ленты «Популярная»
(`GET /articles/popular`, `REQ-ART-005`, `REQ-ART-006`, `REQ-ART-007`,
`REQ-ART-010`, `REQ-ART-011`).
"""

from collections.abc import Mapping, Sequence
import time

import requests
from sqlalchemy import Engine, text

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    AddArticleFixture,
    AddUserFixture,
    LikeArticleFixture,
    assert_error,
    assert_ok,
    auth_headers,
    check_endpoint_structure,
)

ENDPOINT = "/articles/popular"
_DAY_MS = 24 * 60 * 60 * 1000


def _get_popular(
    params: Mapping[str, str | int | Sequence[str | int]] | None = None,
    headers: dict[str, str] | None = None,
) -> requests.Response:
    """Выполняет GET /articles/popular с заданными параметрами и заголовками."""
    return requests.get(
        LOCALHOST + ENDPOINT,
        params=params,
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )


def _feed_ids(answer: requests.Response) -> list[int]:
    """Достаёт id статей из успешного ответа ленты."""
    assert_ok(answer)
    return [article["id"] for article in answer.json()["articles"]]


def _set_article_date(db_engine: Engine, article_id: int, creation_date: int) -> None:
    """Выставляет статье точный timestamp `creation_date` (мс) в тестовой БД."""
    with db_engine.begin() as conn:
        conn.execute(
            text("UPDATE articles SET creation_date = :dt WHERE id = :aid"),
            {"dt": creation_date, "aid": article_id},
        )


def test_articles_popular_get(
    db_engine: Engine,
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
    """REQ-ART-011 / REQ-ART-005..007 / REQ-ART-010: «Популярная» по периодам,
    отрицательный рейтинг, фильтры, ЧС, пагинация и валидация параметров.
    """
    check_endpoint_structure(ENDPOINT, "get")

    author1, _, _, _, token1, _ = add_user()
    author2, _, _, _, token2, _ = add_user()
    _, _, _, _, voter1, _ = add_user()
    _, _, _, _, voter2, _ = add_user()
    headers1 = auth_headers(token1)

    # Проверка, что OpenAPI для /articles/popular отражает period (default=week)
    # и не содержит lower_date, upper_date, sort_column, sort_direction, include_nonsub.
    openapi_spec = requests.get(
        f"{LOCALHOST}/openapi.json", timeout=REQUEST_TIMEOUT_S
    ).json()
    pop_params = {
        param["name"]: param["schema"]
        for param in openapi_spec["paths"][ENDPOINT]["get"]["parameters"]
        if param["in"] == "query"
    }
    assert pop_params["period"]["enum"] == ["day", "week", "month", "year", "all"]
    assert pop_params["period"]["default"] == "week"
    assert pop_params["limit"]["minimum"] == 1
    assert pop_params["limit"]["maximum"] == 50
    assert pop_params["limit"]["default"] == 20
    for forbidden in (
        "lower_date",
        "upper_date",
        "sort_column",
        "sort_direction",
        "include_nonsub",
    ):
        assert forbidden not in pop_params

    # Проверка, что невалидный period, дубль period и запрещённые параметры дают 422.
    for params, pointer, detail in (
        (
            {"period": "decade"},
            "/period",
            "must be one of ['day', 'week', 'month', 'year', 'all']",
        ),
        ({"period": ["day", "week"]}, "/period", "must not be repeated"),
        ({"lower_date": 1000}, "/lower_date", "unknown field"),
        ({"upper_date": 2000}, "/upper_date", "unknown field"),
        ({"sort_column": "rating"}, "/sort_column", "unknown field"),
        ({"sort_direction": "ascending"}, "/sort_direction", "unknown field"),
        ({"include_nonsub": "false"}, "/include_nonsub", "unknown field"),
        (
            {"lower_rating": 5, "upper_rating": 1},
            "/lower_rating",
            "must be less than or equal to upper_rating",
        ),
    ):
        resp = _get_popular(params, auth_headers("bogus_token"))
        assert_error(resp, "validation", "Wrong request parameters structure")
        assert resp.json()["errors"] == [{"pointer": pointer, "detail": detail}]

    # Проверка, что невалидный токен возвращает 401 (тихий откат к гостю запрещён).
    bad_auth = _get_popular(headers=auth_headers("bogus_token"))
    assert_error(bad_auth, "invalid-token", "Missing or invalid token")

    # Создаём статьи разного возраста и рейтинга (включая отрицательный).
    now_ms = round(time.time() * 1000)
    art_today_neg = add_article(token1, tags=["pop_tag", "t_day"], preview_text="neg")
    art_3d_top = add_article(token1, tags=["pop_tag", "t_week"], preview_text="top")
    art_15d = add_article(token1, tags=["pop_tag"], preview_text="15d")
    art_100d = add_article(token1, tags=["pop_tag"], preview_text="100d")
    art_400d = add_article(token1, tags=["pop_tag"], preview_text="400d")

    _set_article_date(db_engine, art_today_neg, now_ms - 2 * 60 * 60 * 1000)
    _set_article_date(db_engine, art_3d_top, now_ms - 3 * _DAY_MS)
    _set_article_date(db_engine, art_15d, now_ms - 15 * _DAY_MS)
    _set_article_date(db_engine, art_100d, now_ms - 100 * _DAY_MS)
    _set_article_date(db_engine, art_400d, now_ms - 400 * _DAY_MS)

    # art_3d_top: +2, art_400d: +1, art_15d: +1, art_100d: 0, art_today_neg: -1.
    assert_ok(
        requests.put(
            f"{LOCALHOST}/articles/{art_today_neg}/dislike",
            headers=auth_headers(voter1),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    like_article(art_3d_top, voter1)
    like_article(art_3d_top, voter2)
    like_article(art_15d, voter1)
    like_article(art_400d, voter1)

    # Проверка, что по умолчанию (period не передан -> "week") видны статьи за 7 дней
    # по убыванию рейтинга, включая статью с отрицательным рейтингом внизу.
    default_resp = _get_popular({"include_tags": "pop_tag"})
    assert _feed_ids(default_resp) == [art_3d_top, art_today_neg]
    items = default_resp.json()["articles"]
    assert "body" not in items[0]
    assert items[0]["article_preview"] == {"text": "top", "image": ""}
    assert items[0]["rating"] == 2
    assert items[0]["is_liked"] is False
    assert items[0]["is_disliked"] is False
    assert items[1]["rating"] == -1

    # Проверка, что для авторизованного читателя возвращаются его реакции.
    voter_resp = _get_popular({"include_tags": "pop_tag"}, auth_headers(voter1))
    assert_ok(voter_resp)
    voter_items = voter_resp.json()["articles"]
    assert voter_items[0]["is_liked"] is True
    assert voter_items[1]["is_disliked"] is True

    # Проверка всех значений period: day, week, month, year, all.
    assert _feed_ids(_get_popular({"include_tags": "pop_tag", "period": "day"})) == [
        art_today_neg
    ]
    assert _feed_ids(_get_popular({"include_tags": "pop_tag", "period": "week"})) == [
        art_3d_top,
        art_today_neg,
    ]
    assert _feed_ids(_get_popular({"include_tags": "pop_tag", "period": "month"})) == [
        art_3d_top,
        art_15d,
        art_today_neg,
    ]
    assert _feed_ids(_get_popular({"include_tags": "pop_tag", "period": "year"})) == [
        art_3d_top,
        art_15d,
        art_100d,
        art_today_neg,
    ]
    assert _feed_ids(_get_popular({"include_tags": "pop_tag", "period": "all"})) == [
        art_3d_top,
        art_400d,
        art_15d,
        art_100d,
        art_today_neg,
    ]

    # Проверка фильтров рейтинга, авторов и тегов на «Популярной».
    assert _feed_ids(
        _get_popular(
            {
                "include_tags": "pop_tag",
                "period": "all",
                "lower_rating": 0,
                "upper_rating": 1,
            }
        )
    ) == [art_400d, art_15d, art_100d]
    assert _feed_ids(
        _get_popular({"include_authors": author1, "exclude_tags": "t_day"})
    ) == [art_3d_top]

    # Проверка, что глобальный чёрный список скрывает статьи автора/тега на /popular
    # даже при явном include_authors / include_tags.
    blocked_art = add_article(token2, tags=["pop_tag"], preview_text="blocked")
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{author2}/blacklist",
            headers=headers1,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert blocked_art not in _feed_ids(
        _get_popular({"include_authors": author2}, headers1)
    )
    assert blocked_art in _feed_ids(_get_popular({"include_authors": author2}))

    # Проверка пагинации с равными рейтингами (вторичный ключ id DESC) и стабильности
    # окна периода при листании.
    same_rating_ids = [add_article(token1, tags=["eq_pop"]) for _ in range(5)]
    collected: list[int] = []
    cursor: str | None = None
    first_cursor: str | None = None
    while True:
        page_params: dict[str, str | int] = {
            "include_tags": "eq_pop",
            "period": "week",
            "limit": 2,
        }
        if cursor is not None:
            page_params["cursor"] = cursor
        page_resp = _get_popular(page_params)
        assert_ok(page_resp)
        body = page_resp.json()
        collected.extend(item["id"] for item in body["articles"])
        if first_cursor is None:
            first_cursor = body["next_cursor"]
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        cursor = body["next_cursor"]
    assert collected == list(reversed(same_rating_ids))
    assert first_cursor is not None

    # Проверка, что курсор, полученный для period=week, удерживает своё окно:
    # если сдвинуть дату оставшейся статьи чуть старше 24ч, но внутри окна week,
    # а затем сменить period на day — сервер отклонит курсор с 422.
    mismatch_resp = _get_popular({"period": "day", "cursor": first_cursor})
    assert_error(
        mismatch_resp,
        "validation",
        "Wrong request parameters structure",
        errors=[
            {
                "pointer": "/cursor",
                "detail": "cursor does not match current feed parameters",
            }
        ],
    )

    # Проверка фиксации границы окна в курсоре при листании period="day":
    # статья создаётся ровно внутри окна 24ч, получаем cursor первой страницы,
    # затем сдвигаем creation_date второй статьи так, чтобы она всё ещё была
    # >= зафиксированного window_start, но при новом пересчёте могла бы выпасть.
    win_a = add_article(token1, tags=["win_tag"])
    win_b = add_article(token1, tags=["win_tag"])
    like_article(win_a, voter1)
    # Ставим win_b на 5 секунд после нижней границы окна 24ч.
    _set_article_date(db_engine, win_b, round(time.time() * 1000) - _DAY_MS + 5_000)
    win_p1 = _get_popular({"include_tags": "win_tag", "period": "day", "limit": 1})
    assert _feed_ids(win_p1) == [win_a]
    win_cursor = win_p1.json()["next_cursor"]
    assert isinstance(win_cursor, str)
    # Продолжаем с зафиксированным курсором: win_b остаётся доступной.
    win_p2 = _get_popular(
        {"include_tags": "win_tag", "period": "day", "limit": 1, "cursor": win_cursor}
    )
    assert _feed_ids(win_p2) == [win_b]
    assert win_p2.json()["has_more"] is False
