"""
Этот файл служит для хранения схемы таблицы `user_nicknames` — реестра всех
текущих и ранее использованных `nickname`, навсегда закреплённых за их
владельцами (см. decisions/0034-nickname-uniqueness-and-cooldown.md).
"""

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import NICKNAME_MAX_LENGTH, Base


class UserNickname(Base):
    __tablename__ = "user_nicknames"

    # Первичный ключ по самому nickname с collation MySQL utf8mb4_0900_ai_ci
    # (без учёта регистра и диакритики) заставляет саму БД гарантировать, что
    # ни текущий, ни прошлый ник пользователя (включая мягко удалённый аккаунт)
    # не может быть занят другим пользователем даже при параллельной гонке
    # (см. decisions/0034-nickname-uniqueness-and-cooldown.md).
    # Предел длины задан общей константой NICKNAME_MAX_LENGTH (32), как в
    # users.nickname и user_name_history.old_name.
    nickname: Mapped[str] = mapped_column(String(NICKNAME_MAX_LENGTH), primary_key=True)

    # Владелец закреплённого ника. При мягком удалении (users.is_deleted=True,
    # см. decisions/0005-soft-delete.md) строка users остаётся, поэтому все
    # закрепления сохраняются навсегда; ondelete="CASCADE" срабатывает только
    # при физическом удалении строки пользователя. Непокрытый внешний ключ
    # явно индексируется (index=True) для быстрого FK-поиска и выборок по юзеру.
    username: Mapped[str] = mapped_column(
        ForeignKey("users.username", ondelete="CASCADE"), index=True
    )
