"""
Этот файл служит для хранения схемы таблицы article_reactions — взаимоисключающих
реакций пользователей на статьи (лайк или дизлайк; см. db/article.py::like,
dislike и decisions/0026-unified-reaction-tables.md).
"""

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, ReactionType


class ArticleReaction(Base):
    __tablename__ = "article_reactions"

    # Единая fan-out таблица вместо пары article_likes / article_dislikes
    # (см. decisions/0002-db-write-pattern-and-indexes.md и
    # decisions/0026-unified-reaction-tables.md): у каждой реакции своя строка
    # вместо счётчиков на статье (нет горячей строки), а составной PK
    # (article_id, username) на уровне БД запрещает одновременные лайк и дизлайк
    # одного пользователя на одну статью.
    #
    # article_id лидирует в составном PK — это совпадает с основным запросом
    # («сколько лайков/дизлайков у статьи», «реагировал ли X на статью Y»), PK
    # уже покрывает такой поиск, отдельный индекс не нужен.
    # ondelete="CASCADE" — реакция бессмысленна без статьи.
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True
    )

    # Тот, кто поставил реакцию, а не автор статьи.
    # ondelete="CASCADE" — в отличие от Article.author_username (авторство
    # контента), реакция не является контентом: при удалении пользователя его
    # реакции удаляются вместе с ним; index=True покрывает FK на users.username
    # и обратный поиск по пользователю.
    username: Mapped[str] = mapped_column(
        ForeignKey("users.username", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )

    # String(16) с запасом вмещает значения ReactionType ('like', 'dislike');
    # допустимые значения закреплены CHECK-ограничением ниже.
    reaction_type: Mapped[str] = mapped_column(String(16), nullable=False)

    __table_args__ = (
        CheckConstraint(
            f"reaction_type IN ('{ReactionType.LIKE.value}', "
            f"'{ReactionType.DISLIKE.value}')",
            name="ck_article_reactions_type",
        ),
    )
