"""
Этот файл служит для хранения схемы таблицы refresh_tokens — долгоживущих
токенов для продления сессии без повторного ввода пароля (см.
decisions/0003-token-based-auth, db/auth.py).
"""

from sqlalchemy import ForeignKey, String, BigInteger
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    # SHA-256 hexdigest (64 hex-символа) от случайного refresh-токена — хранится
    # в виде хеша, чтобы утечка БД не позволяла продлевать чужие сессии; сам хеш
    # служит первичным ключом (как и у AccessToken).
    token: Mapped[str] = mapped_column(String(64), primary_key=True)

    # FK на users.username. ondelete="CASCADE" — та же причина, что и у
    # AccessToken (токен эфемерен). По username ищем при отзыве всех сессий
    # пользователя разом (см. db/auth.py::revoke_all_tokens).
    username: Mapped[str] = mapped_column(
        ForeignKey("users.username", ondelete="CASCADE"), index=True
    )

    # Долгий срок жизни (~30 дней, см. config.refresh_token_lifetime_ms), но с
    # ротацией при каждом использовании: при вызове /auth/refresh эта строка
    # удаляется и создаётся новая, поэтому токен срабатывает только один раз.
    # Повторное предъявление просто отклоняется как неизвестный токен: сервер не
    # отличает его от случайной строки и другие сессии не отзывает. Reuse
    # detection осознанно отложен для прототипа (см. decisions/0012).
    expires_at: Mapped[int] = mapped_column(BigInteger)
