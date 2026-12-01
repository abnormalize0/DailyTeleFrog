"""
Этот файл служит для хранения схемы таблицы user_relations — взаимоисключающих
связей пользователя с другими пользователями (подписка или блокировка; см.
db/user.py::sub_user, block_user и
decisions/0021-unified-subscription-blacklist-tables.md).
"""

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, RelationType


class UserRelation(Base):
    __tablename__ = "user_relations"

    # Единая fan-out таблица вместо пары user_subscriptions / user_blacklist:
    # составной PK (username, target_username) на уровне БД запрещает
    # одновременную подписку и блокировку одного и того же пользователя.
    # username лидирует в PK, что совпадает с основным запросом («на кого
    # подписан / кого заблокировал username»).
    # ondelete="CASCADE" — связь бессмысленна без её инициатора.
    username: Mapped[str] = mapped_column(
        ForeignKey("users.username", ondelete="CASCADE"), primary_key=True
    )

    # Оба поля — FK на users.username. ondelete="CASCADE" — при удалении
    # целевого пользователя связь теряет смысл; index=True ускоряет поиск
    # входящих связей (например, при удалении аккаунта в user.delete).
    target_username: Mapped[str] = mapped_column(
        ForeignKey("users.username", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )

    # String(16) с запасом вмещает значения RelationType ('subscription',
    # 'blacklist'); допустимые значения закреплены CHECK-ограничением ниже.
    relation_type: Mapped[str] = mapped_column(String(16), nullable=False)

    __table_args__ = (
        CheckConstraint(
            f"relation_type IN ('{RelationType.SUBSCRIPTION.value}', "
            f"'{RelationType.BLACKLIST.value}')",
            name="ck_user_relations_type",
        ),
    )
