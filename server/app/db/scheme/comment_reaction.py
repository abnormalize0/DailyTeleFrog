"""
Этот файл служит для хранения схемы таблицы comment_reactions — взаимоисключающих
реакций пользователей на комментарии (лайк или дизлайк; см. db/comment.py::like,
dislike и decisions/0026-unified-reaction-tables.md).
"""

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, ReactionType


class CommentReaction(Base):
    __tablename__ = "comment_reactions"

    # Единая fan-out таблица вместо пары comment_likes / comment_dislikes,
    # тот же паттерн, что и ArticleReaction (см. её комментарии и
    # decisions/0026-unified-reaction-tables.md): составной PK
    # (comment_id, username) на уровне БД запрещает одновременные лайк и дизлайк
    # одного пользователя на один комментарий, а лидирующий comment_id покрывает
    # выборки реакций по комментарию без отдельного индекса.
    # ondelete="CASCADE" — реакция бессмысленна без комментария.
    comment_id: Mapped[int] = mapped_column(
        ForeignKey("comments.id", ondelete="CASCADE"), primary_key=True
    )

    # Тот, кто поставил реакцию, а не автор комментария.
    # ondelete="CASCADE" — реакция, а не контент (см. ArticleReaction);
    # index=True покрывает FK на users.username.
    username: Mapped[str] = mapped_column(
        ForeignKey("users.username", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )

    # String(16) с запасом вмещает значения ReactionType ('like', 'dislike').
    # Явный utf8mb4_0900_bin (бинарное NO PAD сравнение) нужен, чтобы CHECK и
    # SQL-запросы не наследовали utf8mb4_0900_ai_ci: иначе MySQL пропускает
    # 'LIKE', 'lïke' и т.п., которые расходятся с точными значениями ReactionType.
    # Глобальный collation таблицы и колонки username при этом не меняется.
    reaction_type: Mapped[str] = mapped_column(
        String(16, collation="utf8mb4_0900_bin"), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            f"reaction_type IN ('{ReactionType.LIKE.value}', "
            f"'{ReactionType.DISLIKE.value}')",
            name="ck_comment_reactions_type",
        ),
    )
