"""
Этот файл служит для хранения схемы таблицы tag_relations — взаимоисключающих
связей пользователя с тегами (подписка или блокировка; см. db/user.py::sub_tag,
block_tag и decisions/0021-unified-subscription-blacklist-tables.md).
"""

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import TAG_NAME_MAX_LENGTH, Base, RelationType


class TagRelation(Base):
    __tablename__ = "tag_relations"

    # Единая fan-out таблица вместо пары tag_subscriptions / tag_blacklist:
    # составной PK (username, tag_name) на уровне БД запрещает одновременную
    # подписку и блокировку одного и того же тега.
    # username лидирует в PK, что напрямую покрывает основной запрос
    # («подписки/блокировки тегов пользователя»), поэтому отдельный индекс на
    # username не нужен (см. decisions/0002-db-write-pattern-and-indexes.md).
    # ondelete="CASCADE" — связь бессмысленна без пользователя.
    username: Mapped[str] = mapped_column(
        ForeignKey("users.username", ondelete="CASCADE"), primary_key=True
    )

    # String(TAG_NAME_MAX_LENGTH) (64) — общая константа с
    # article_tags.tag_name (см. decisions/0024).
    # Регистр при сравнении не учитывается (см. base.py).
    tag_name: Mapped[str] = mapped_column(String(TAG_NAME_MAX_LENGTH), primary_key=True)

    # String(16) с запасом вмещает значения RelationType ('subscription',
    # 'blacklist'). Явный utf8mb4_0900_bin (бинарное NO PAD сравнение) нужен,
    # чтобы CHECK и SQL-запросы не наследовали utf8mb4_0900_ai_ci: иначе MySQL
    # пропускает 'SUBSCRIPTION', 'BLACKLIST', 'blácklist' и т.п., которые
    # расходятся с точными значениями RelationType. Глобальный collation таблицы
    # и колонок username / tag_name при этом не меняется.
    relation_type: Mapped[str] = mapped_column(
        String(16, collation="utf8mb4_0900_bin"), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            f"relation_type IN ('{RelationType.SUBSCRIPTION.value}', "
            f"'{RelationType.BLACKLIST.value}')",
            name="ck_tag_relations_type",
        ),
    )
