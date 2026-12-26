"""
Этот файл служит для хранения схемы таблицы users — основной сущности
пользователя, на которую по username ссылаются все остальные таблицы.
"""

from sqlalchemy import BigInteger, String, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from .base import NICKNAME_MAX_LENGTH, Base


class User(Base):
    __tablename__ = "users"
    # Явные стабильные имена ограничений уникальности нужны для детерминированного
    # определения конфликтующего поля при MySQL 1062 (ER_DUP_ENTRY) в гонках
    # регистрации и смены ника (см. decisions/0034-nickname-uniqueness-and-cooldown.md).
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        UniqueConstraint("nickname", name="uq_users_nickname"),
    )

    # Первичный ключ пользователя — не суррогатный id, а сам username: это уже
    # готовый уникальный человекочитаемый идентификатор, которым и так
    # оперируют все API-методы, поэтому он же используется как внешний ключ
    # во всех связанных таблицах (лайки, подписки, статьи и т.д.). Не меняется
    # после регистрации, в отличие от nickname. Регистр при сравнении не
    # учитывается (см. base.py). String(32) — разумный предел длины логина.
    username: Mapped[str] = mapped_column(String(32), primary_key=True)

    # Уникальность email задаётся явным UniqueConstraint uq_users_email в
    # __table_args__: по email тоже можно войти (см. /auth/login: username или
    # email). Ограничение живёт в самой базе, а не только в коде, чтобы гонка из
    # двух параллельных регистраций не создала дубликат (см.
    # dailytelefrog-db-schema). Регистр при сравнении не учитывается (см.
    # base.py). String(255) — 254 символа: максимальная длина email по RFC 5321,
    # с запасом в 1 символ.
    email: Mapped[str] = mapped_column(String(255))

    # Отображаемое имя: уникально среди всех аккаунтов (uq_users_nickname в
    # __table_args__), а все текущие и прошлые ники дополнительно закреплены за
    # владельцем в user_nicknames (см.
    # decisions/0034-nickname-uniqueness-and-cooldown.md).
    # В отличие от username может меняться (не чаще 1 раза в 7 дней) — при каждом
    # изменении прежнее написание уходит в UserNameHistory, поэтому длина задана
    # общей константой NICKNAME_MAX_LENGTH (32).
    nickname: Mapped[str] = mapped_column(String(NICKNAME_MAX_LENGTH))

    # Мс с 1970 года, до которых запрещена следующая смена nickname на другой
    # (NULL до первой смены; см. decisions/0034-nickname-uniqueness-and-cooldown.md).
    # Храним именно момент снятия ограничения, а не время прошлой смены: так
    # будущее изменение интервала в config.py не сдвинет задним числом уже
    # показанную пользователю дату, а чтение в GET /users/me идёт напрямую.
    nickname_change_available_at: Mapped[int | None] = mapped_column(
        BigInteger, default=None
    )

    # Хранится PBKDF2-HMAC-SHA256 хеш пароля в формате
    # "<итерации>$<соль-hex>$<хеш-hex>" (см. db/user.py::_hash_password), не
    # пароль в открытом виде. 128 символов хватает с запасом (сейчас формат
    # занимает ~104 символа при 600 000 итераций). deferred=True — колонка не
    # подгружается при обычных запросах пользователя (запрашивается отдельно,
    # только там, где реально нужна проверка пароля), чтобы хеш пароля лишний
    # раз не оказывался в памяти/логах ORM.
    password: Mapped[str] = mapped_column(String(128), deferred=True)

    # Мс с 1970 года — единый формат времени по всему проекту, чтобы не
    # путаться при сравнении дат из разных таблиц.
    creation_date: Mapped[int] = mapped_column(BigInteger)

    # Optional — у пользователя может не быть аватара при регистрации.
    # String(2048) — HTTP(S) URL на внешнее хранилище (см.
    # decisions/0032-content-limits-blocks-and-server-preview.md).
    avatar: Mapped[str | None] = mapped_column(String(2048))

    # Optional — описание профиля необязательно. String(1024) задаёт единый
    # лимит в символах (кодовых точках Unicode) и для MySQL, и для API-схемы
    # (см. src/api/schemas/base.py::DESCRIPTION_MAX_LENGTH).
    description: Mapped[str | None] = mapped_column(String(1024))

    # Мягкое удаление (см. decisions/0005-soft-delete.md): строка остаётся, потому
    # что на неё ссылаются статьи и комментарии. username и email остаются занятыми.
    # server_default=false() дублирует default=False на уровне MySQL, чтобы
    # прямые SQL-вставки в строгом sql_mode без явного is_deleted тоже
    # получали FALSE вместо ошибки 1364.
    is_deleted: Mapped[bool] = mapped_column(default=False, server_default=false())
