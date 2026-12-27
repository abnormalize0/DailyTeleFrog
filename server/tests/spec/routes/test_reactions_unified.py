"""
E2E-тесты единых таблиц реакций (`article_reactions`, `comment_reactions`):
снятие только своего типа реакции и взаимоисключение лайка и дизлайка
при параллельных HTTP-запросах.
"""

import contextlib
import threading

import pytest
import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_ok,
    auth_headers,
    AddArticleFixture,
    AddCommentFixture,
    AddUserFixture,
)

PARALLEL_REACTION_REQUESTS = 8
CONCURRENT_TIMEOUT_S = max(REQUEST_TIMEOUT_S, 30)


def _get_reaction_state(
    resource: str, entity_id: int, access_token: str
) -> dict[str, object]:
    """Читает счётчики и флаги реакций статьи или комментария через API."""
    endpoint = (
        f"/articles/{entity_id}/data"
        if resource == "article"
        else f"/comments/{entity_id}/data"
    )
    answer = requests.get(
        f"{LOCALHOST}{endpoint}",
        params={"requested_data": ["likes", "dislikes", "is_liked", "is_disliked"]},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 200)
    data = answer.json()
    assert isinstance(data, dict)
    return data


@pytest.mark.parametrize("resource", ["article", "comment"])
def test_reaction_delete_does_not_remove_opposite_reaction(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
    resource: str,
) -> None:
    """DELETE /like не снимает существующий дизлайк, а DELETE /dislike — лайк."""
    author_token = add_user()[4]
    reader_token = add_user()[4]
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)
    entity_id = article_id if resource == "article" else comment_id
    path = (
        f"/articles/{entity_id}" if resource == "article" else f"/comments/{entity_id}"
    )

    assert_ok(
        requests.put(
            f"{LOCALHOST}{path}/dislike",
            headers=auth_headers(reader_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    # Снятие лайка не должно затронуть дизлайк.
    assert_ok(
        requests.delete(
            f"{LOCALHOST}{path}/like",
            headers=auth_headers(reader_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert _get_reaction_state(resource, entity_id, reader_token) == {
        "likes": 0,
        "dislikes": 1,
        "is_liked": False,
        "is_disliked": True,
    }

    # Переключаемся на лайк: DELETE /dislike не должен трогать лайк.
    assert_ok(
        requests.put(
            f"{LOCALHOST}{path}/like",
            headers=auth_headers(reader_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            f"{LOCALHOST}{path}/dislike",
            headers=auth_headers(reader_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert _get_reaction_state(resource, entity_id, reader_token) == {
        "likes": 1,
        "dislikes": 0,
        "is_liked": True,
        "is_disliked": False,
    }


@pytest.mark.parametrize("resource", ["article", "comment"])
def test_concurrent_put_like_and_dislike_never_both_true(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
    resource: str,
) -> None:
    """Параллельные PUT /like и PUT /dislike одного пользователя не дают 500
    и оставляют ровно одну реакцию (`is_liked ^ is_disliked`, `likes + dislikes == 1`).
    """
    author_token = add_user()[4]
    reader_token = add_user()[4]
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)
    entity_id = article_id if resource == "article" else comment_id
    path = (
        f"/articles/{entity_id}" if resource == "article" else f"/comments/{entity_id}"
    )

    barrier = threading.Barrier(PARALLEL_REACTION_REQUESTS)
    codes: list[int] = []
    errors: list[Exception] = []

    def _worker(index: int) -> None:
        kind = "like" if index % 2 == 0 else "dislike"
        try:
            barrier.wait()
            resp = requests.put(
                f"{LOCALHOST}{path}/{kind}",
                headers=auth_headers(reader_token),
                timeout=CONCURRENT_TIMEOUT_S,
            )
            codes.append(resp.status_code)
        except (requests.RequestException, threading.BrokenBarrierError) as exc:
            errors.append(exc)
            with contextlib.suppress(threading.BrokenBarrierError):
                barrier.abort()

    threads = [
        threading.Thread(target=_worker, args=(idx,))
        for idx in range(PARALLEL_REACTION_REQUESTS)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=CONCURRENT_TIMEOUT_S + 5)

    if errors:
        raise errors[0]
    assert all(not thread.is_alive() for thread in threads)
    assert codes == [204] * PARALLEL_REACTION_REQUESTS

    data = _get_reaction_state(resource, entity_id, reader_token)
    assert data["is_liked"] != data["is_disliked"]
    likes = data["likes"]
    dislikes = data["dislikes"]
    assert isinstance(likes, int) and isinstance(dislikes, int)
    assert likes + dislikes == 1
