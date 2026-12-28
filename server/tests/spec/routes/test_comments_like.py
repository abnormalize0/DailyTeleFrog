"""
E2e-тесты маршрутов `/comments/{id}/like` (`PUT`, `DELETE`).
Спецификация: `REQ-CMT-006`, `REQ-CMT-007`, `REQ-USR-009`, `decisions/0026`.
"""

from tests.helpers import AddArticleFixture, AddCommentFixture, AddUserFixture
from tests.spec.routes._reaction_helpers import (
    assert_reaction_delete_contract,
    assert_reaction_put_contract,
)


def test_comments_like_put(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    _, _, _, _, author_token, _ = add_user()
    _, _, _, _, reader_token, _ = add_user()
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)
    other_comment_id = add_comment(author_token, article_id)
    assert_reaction_put_contract(
        resource="comment",
        reaction="like",
        entity_id=comment_id,
        other_entity_id=other_comment_id,
        author_token=author_token,
        reader_token=reader_token,
    )


def test_comments_like_delete(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    _, _, _, _, author_token, _ = add_user()
    _, _, _, _, reader_token, _ = add_user()
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)
    assert_reaction_delete_contract(
        resource="comment",
        reaction="like",
        entity_id=comment_id,
        author_token=author_token,
        reader_token=reader_token,
    )
