"""
E2e-тесты маршрутов `/articles/{id}/like` (`PUT`, `DELETE`).
Спецификация: `REQ-ART-009`, `REQ-ART-010`, `REQ-USR-009`, `decisions/0026`.
"""

from tests.helpers import AddArticleFixture, AddUserFixture
from tests.spec.routes._reaction_helpers import (
    assert_reaction_delete_contract,
    assert_reaction_put_contract,
)


def test_articles_like_put(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    _, _, _, _, author_token, _ = add_user()
    _, _, _, _, reader_token, _ = add_user()
    article_id = add_article(author_token)
    other_article_id = add_article(author_token)
    assert_reaction_put_contract(
        resource="article",
        reaction="like",
        entity_id=article_id,
        other_entity_id=other_article_id,
        author_token=author_token,
        reader_token=reader_token,
    )


def test_articles_like_delete(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    _, _, _, _, author_token, _ = add_user()
    _, _, _, _, reader_token, _ = add_user()
    article_id = add_article(author_token)
    assert_reaction_delete_contract(
        resource="article",
        reaction="like",
        entity_id=article_id,
        author_token=author_token,
        reader_token=reader_token,
    )
