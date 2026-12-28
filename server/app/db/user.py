"""
Этот файл служит для хранения логики работы с пользователями: регистрация,
проверка пароля, профиль, подписки/блок-листы на тегов и пользователей, рейтинг.
"""

from . import scheme
from .rows import (
    add_if_missing,
    extract_duplicate_key_name,
    is_duplicate_entry_error,
)
from .scheme.base import ReactionType, RelationType
from collections.abc import Sequence
from sqlalchemy import case, false, func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, Session
from typing import Literal, TypeVar, overload
import hashlib
import hmac
import os
import time

from .. import config, request_status

_T = TypeVar("_T")
_UserScalarColumn = (
    InstrumentedAttribute[str]
    | InstrumentedAttribute[str | None]
    | InstrumentedAttribute[int]
    | InstrumentedAttribute[int | None]
)
_USER_SCALAR_COLUMNS: dict[str, _UserScalarColumn] = {
    "avatar": scheme.User.avatar,
    "nickname": scheme.User.nickname,
    "email": scheme.User.email,
    "description": scheme.User.description,
    "creation_date": scheme.User.creation_date,
    "nickname_change_available_at": scheme.User.nickname_change_available_at,
}

# PBKDF2-HMAC-SHA256 — хеш пароля из стандартной библиотеки (hashlib), без
# сторонней зависимости (bcrypt/argon2 не в stdlib). 600 000 итераций — текущая
# рекомендация OWASP для этого алгоритма.
_PBKDF2_HASH_NAME = "sha256"
_PASSWORD_HASH_ITERATIONS = 600_000
_PASSWORD_SALT_BYTES = 16
# Фиктивный хеш с теми же параметрами PBKDF2 для несуществующих и удалённых
# аккаунтов: проверка против него выравнивает время ответа и не тратит CPU на
# генерацию хеша при старте модуля.
_DUMMY_PASSWORD_HASH = (
    f"{_PASSWORD_HASH_ITERATIONS}"
    f"${'00' * _PASSWORD_SALT_BYTES}"
    f"${'00' * hashlib.new(_PBKDF2_HASH_NAME).digest_size}"
)


def _hash_password(password: str) -> str:
    """Хеширует пароль в открытом виде для хранения в User.password.

    Args:
        password: пароль в открытом виде.

    Returns:
        Строка вида "<итерации>$<соль-hex>$<хеш-hex>": число итераций и соль
        хранятся вместе с хешем, чтобы _verify_password могла его повторить.
    """
    salt = os.urandom(_PASSWORD_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        _PBKDF2_HASH_NAME, password.encode("utf-8"), salt, _PASSWORD_HASH_ITERATIONS
    )
    return f"{_PASSWORD_HASH_ITERATIONS}${salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    """Проверяет пароль в открытом виде против хеша из _hash_password.

    Args:
        password: пароль в открытом виде, введённый пользователем.
        stored: значение колонки User.password.

    Returns:
        `True`, если пароль совпадает, иначе `False`.
    """
    iterations, salt_hex, digest_hex = stored.split("$")
    salt = bytes.fromhex(salt_hex)
    computed = hashlib.pbkdf2_hmac(
        _PBKDF2_HASH_NAME, password.encode("utf-8"), salt, int(iterations)
    )
    # compare_digest вместо == — защита от timing-атак при сравнении хешей.
    return hmac.compare_digest(computed.hex(), digest_hex)


def is_user_not_exist(
    session: Session, username: str | None = None, email: str | None = None
) -> bool:
    """Проверяет, существует ли пользователь с указанным username или email.
    Удалённый аккаунт считается несуществующим: к нему нельзя обратиться через
    подписки, чтение профиля и связанные таблицы (см.
    decisions/0005-soft-delete.md).

    Граница применения: использовать только когда сама строка `users` не нужна,
    а операция идёт с другой (дочерней/связующей) таблицей (например,
    `_set_tag_relation`, `_get_user_list_field`, `get_rating` или проверки из
    `backend.py`). Если функция и так читает или изменяет строку/колонку `users`,
    нужно делать одиночный `SELECT ... WHERE is_deleted IS FALSE` и проверять
    `row is None` вместо предварительного вызова `is_user_not_exist`.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя для поиска (взаимоисключающе с email;
            допустима пустая строка, если передан непустой email).
        email: email пользователя для поиска (взаимоисключающе с username;
            допустима пустая строка, если передан непустой username).

    Returns:
        `True`, если пользователь не найден или удалён, иначе `False`.

    Raises:
        ValueError: если переданы оба непустых идентификатора или не передан ни один.
    """
    # Требуем ровно один непустой идентификатор, чтобы второй аргумент не
    # перезаписывал результат первого и пустой вызов не маскировался под NotFound.
    if bool(username) == bool(email):
        raise ValueError("Specify exactly one of username or email")
    query = session.query(scheme.User.username).where(scheme.User.is_deleted.is_(False))
    if username:
        found = query.where(scheme.User.username == username.lower()).scalar()
    else:
        found = query.where(scheme.User.email == email).scalar()
    return found is None


def add_user(
    session: Session,
    username: str,
    nickname: str,
    password: str,
    email: str,
    avatar: str | None = None,
    description: str | None = None,
) -> request_status.Status:
    """Регистрирует нового пользователя.

    Args:
        session: сессия SQLAlchemy.
        username: уникальный идентификатор пользователя.
        nickname: отображаемое имя.
        password: пароль в открытом виде (хешируется перед сохранением).
        email: email пользователя.
        avatar: ссылка на аватар.
        description: описание профиля.

    Returns:
        `Status`:
            - OK — пользователь успешно создан и его стартовый nickname закреплён.
            - Conflict — username, email или nickname уже заняты (включая прошлые
              ники других пользователей и мягко удалённые аккаунты). Откат
              транзакции делает API-метод.
    """
    # Храним username строго в нижнем регистре, чтобы Python-сравнения не
    # расходились с регистронезависимой collation MySQL (utf8mb4_0900_ai_ci).
    username = username.lower()
    # Без is_user_not_exist: username, email и nickname удалённого аккаунта
    # (а также прошлые ники в user_nicknames) остаются заняты навсегда (см.
    # decisions/0005-soft-delete.md и
    # decisions/0034-nickname-uniqueness-and-cooldown.md).
    if session.get(scheme.User, username) is not None:
        return request_status.Status.error(
            request_status.ErrorType.Conflict,
            f"User with username {username} already exists",
        )
    if get_username_by_email(session, email) is not None:
        return request_status.Status.error(
            request_status.ErrorType.Conflict,
            f"User with email {email} already exists",
        )
    if get_username_by_nickname(session, nickname) is not None:
        return request_status.Status.error(
            request_status.ErrorType.Conflict,
            f"User with nickname {nickname} already exists",
        )
    user = scheme.User(
        username=username,
        nickname=nickname,
        password=_hash_password(password),
        creation_date=round(time.time() * 1000),
        email=email,
        avatar=avatar,
        description=description,
    )
    session.add(user)
    # Раздельные flush для users и user_nicknames задают единый порядок блокировок
    # (users.uq_users_nickname -> user_nicknames.PRIMARY, как в update_nickname)
    # и позволяют точно различать PRIMARY users и user_nicknames. При гонке
    # определяем сработавший ключ строго по явному имени (без тихого фолбэка:
    # нераспознанный ключ пробрасывается как 500, см. decisions/0034).
    try:
        session.flush()
    except IntegrityError as exc:
        dup_key = extract_duplicate_key_name(exc)
        if dup_key in ("users.PRIMARY", "PRIMARY"):
            return request_status.Status.error(
                request_status.ErrorType.Conflict,
                f"User with username {username} already exists",
            )
        if dup_key in ("users.uq_users_email", "uq_users_email"):
            return request_status.Status.error(
                request_status.ErrorType.Conflict,
                f"User with email {email} already exists",
            )
        if dup_key in ("users.uq_users_nickname", "uq_users_nickname"):
            return request_status.Status.error(
                request_status.ErrorType.Conflict,
                f"User with nickname {nickname} already exists",
            )
        raise

    session.add(scheme.UserNickname(nickname=nickname, username=username))
    try:
        session.flush()
    except IntegrityError as exc:
        if extract_duplicate_key_name(exc) in ("user_nicknames.PRIMARY", "PRIMARY"):
            return request_status.Status.error(
                request_status.ErrorType.Conflict,
                f"User with nickname {nickname} already exists",
            )
        raise
    return request_status.Status.ok()


def _get_active_user(session: Session, username: str) -> scheme.User | None:
    """Возвращает ORM-объект неудалённого пользователя за один SELECT.

    Используется в операциях изменения строки `users`, чтобы совместить проверку
    существования и загрузку записи без лишнего `is_user_not_exist`.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя в нижнем регистре.

    Returns:
        Объект `scheme.User`, если пользователь существует и не удалён,
        иначе `None`.
    """
    user: scheme.User | None = (
        session.query(scheme.User)
        .where(scheme.User.username == username, scheme.User.is_deleted.is_(False))
        .scalar()
    )
    return user


def delete(session: Session, username: str) -> request_status.Status:
    """Мягко удаляет аккаунт и убирает подписки и блокировки других пользователей
    на него: иначе в их списках остался бы недоступный аккаунт. Его собственные
    подписки не влияют ни на кого, поэтому остаются.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.

    Returns:
        `Status`:
            - OK — аккаунт удалён.
            - NotFound — пользователь не найден.
    """
    username = username.lower()
    user = _get_active_user(session, username)
    if user is None:
        return request_status.not_found("user with username", username)
    user.is_deleted = True
    session.query(scheme.UserRelation).where(
        scheme.UserRelation.target_username == username
    ).delete()
    session.flush()
    return request_status.Status.ok()


def get_username_by_email(session: Session, email: str) -> str | None:
    """Возвращает username пользователя с указанным email, в том числе удалённого:
    его email остаётся занятым.

    Args:
        session: сессия SQLAlchemy.
        email: email пользователя.

    Returns:
        username (str), либо `None`, если пользователь с таким email не найден.
    """
    row = session.query(scheme.User.username).where(scheme.User.email == email).first()
    return None if row is None else row[0]


def get_username_by_nickname(session: Session, nickname: str) -> str | None:
    """Возвращает username владельца `nickname` среди всех закреплённых текущих
    и прошлых ников (включая мягко удалённые аккаунты, сравнение по MySQL
    `utf8mb4_0900_ai_ci`).

    Args:
        session: сессия SQLAlchemy.
        nickname: проверяемое отображаемое имя.

    Returns:
        username (str) владельца или `None`, если никнейм свободен.
    """
    row = (
        session.query(scheme.UserNickname.username)
        .where(scheme.UserNickname.nickname == nickname)
        .first()
    )
    if row is not None:
        return row[0]
    # Страховка для пользователей, добавленных прямой вставкой в `users` без
    # `add_user` (например, через фикстуру `user_row` в unit-тестах).
    user_row_match = (
        session.query(scheme.User.username)
        .where(scheme.User.nickname == nickname)
        .first()
    )
    return None if user_row_match is None else user_row_match[0]


def authenticate(
    session: Session,
    password: str,
    username: str | None = None,
    email: str | None = None,
    for_update: bool = False,
) -> str | None:
    """Проверяет пароль пользователя, найденного по username или email, под
    блокировкой строки пользователя и возвращает его username.

    Чтение username, хеша пароля и проверка is_deleted выполняются с блокировкой
    строго по первичному ключу (`PRIMARY`): это закрывает гонку на время PBKDF2
    против смены пароля, удаления аккаунта и logout-all, исключает повторное
    чтение после проверки пароля и предотвращает дедлок с `update_email`
    (встречный порядок блокировок индекса `email` и `PRIMARY`).
    Даже если пользователь не найден или удалён, проверка PBKDF2 всё равно
    выполняется против фиктивного хеша для защиты от timing-атак.

    Args:
        session: сессия SQLAlchemy.
        password: пароль для проверки.
        username: имя пользователя для поиска (взаимоисключающе с email;
            допустима пустая строка, если передан непустой email).
        email: email пользователя для поиска (взаимоисключающе с username;
            допустима пустая строка, если передан непустой username).
        for_update: если `True`, берёт эксклюзивную блокировку (`FOR UPDATE`, для
            операций, меняющих строку `users`); если `False`, берёт разделяемую
            (`FOR SHARE`, для `login` — не блокирует параллельные входы, статьи и
            реакции, но ждёт `FOR UPDATE`).

    Returns:
        `username` в нижнем регистре, если пользователь найден, не удалён и
        `password` совпадает; иначе `None`.

    Raises:
        ValueError: если переданы оба непустых идентификатора или не передан ни один.
    """
    if bool(username) == bool(email):
        raise ValueError("Specify exactly one of username or email")
    auth_username: str | None = None
    stored_hash = _DUMMY_PASSWORD_HASH
    if username:
        target_username = username.lower()
        user_row = (
            session.query(scheme.User.username, scheme.User.password)
            .where(
                scheme.User.username == target_username,
                scheme.User.is_deleted.is_(False),
            )
            .with_for_update(read=not for_update)
            .first()
        )
        if user_row is not None:
            auth_username, stored_hash = user_row.username, user_row.password
    else:
        # Сначала находим username без блокировки, а блокируем строго по PRIMARY KEY
        # без email в WHERE: иначе оптимизатор пошёл бы по индексу email (email ->
        # PRIMARY), что даёт дедлок с update_email (PRIMARY -> email).
        found_username = (
            session.query(scheme.User.username)
            .where(scheme.User.email == email, scheme.User.is_deleted.is_(False))
            .scalar()
        )
        if found_username is not None:
            email_row = (
                session.query(
                    scheme.User.username,
                    scheme.User.password,
                    (scheme.User.email == email).label("email_matches"),
                )
                .where(
                    scheme.User.username == found_username,
                    scheme.User.is_deleted.is_(False),
                )
                .with_for_update(read=not for_update)
                .first()
            )
            if email_row is not None and email_row.email_matches:
                auth_username = email_row.username
                stored_hash = email_row.password
    # Запускаем PBKDF2 даже при отсутствии пользователя или его удалении, чтобы
    # время ответа не раскрывало существование аккаунта (timing-атака).
    password_ok = _verify_password(password, stored_hash)
    if auth_username is None or not password_ok:
        return None
    return auth_username.lower()


def check_password(
    session: Session,
    password: str,
    username: str | None = None,
    email: str | None = None,
) -> bool:
    """Проверяет пароль пользователя, найденного по username или email.

    Блокирует строку пользователя (FOR UPDATE) до конца транзакции, чтобы
    последующие изменения (удаление аккаунта, смена пароля) выполнялись
    последовательно с параллельными проверками и выпуском токенов и без
    дедлока повышения блокировки S -> X.

    Args:
        session: сессия SQLAlchemy.
        password: пароль для проверки.
        username: имя пользователя для поиска (взаимоисключающе с email;
            допустима пустая строка, если передан непустой email).
        email: email пользователя для поиска (взаимоисключающе с username;
            допустима пустая строка, если передан непустой username).

    Returns:
        `True`, если пользователь найден, не удалён и `password` совпадает;
        иначе `False` (PBKDF2 при этом выполняется против фиктивного хеша для
        защиты от timing-атак).

    Raises:
        ValueError: если переданы оба непустых идентификатора или не передан ни один.
    """
    return (
        authenticate(
            session=session,
            password=password,
            username=username,
            email=email,
            for_update=True,
        )
        is not None
    )


def change_password(
    session: Session, password: str, username: str
) -> request_status.Status:
    """Меняет пароль пользователя.

    Args:
        session: сессия SQLAlchemy.
        password: новый пароль в открытом виде (хешируется перед сохранением).
        username: имя пользователя.

    Returns:
        `Status`:
            - OK — пароль успешно изменен.
            - NotFound — пользователь не найден.
    """
    username = username.lower()
    user = _get_active_user(session, username)
    if user is None:
        return request_status.not_found("user with username", username)
    user.password = _hash_password(password)
    session.flush()
    return request_status.Status.ok()


def update_email(session: Session, username: str, email: str) -> request_status.Status:
    """Обновляет email пользователя.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        email: новый email.

    Returns:
        `Status`:
            - OK — email успешно обновлен.
            - NotFound — пользователь не найден.
            - Conflict — email занят другим пользователем. Откат транзакции делает
              API-метод.
    """
    username = username.lower()
    user = _get_active_user(session, username)
    if user is None:
        return request_status.not_found("user with username", username)
    email_taken = request_status.Status.error(
        request_status.ErrorType.Conflict,
        f"User with email {email} already exists",
    )
    # Свой текущий email конфликтом не считается: повторный PUT не должен падать.
    owner = get_username_by_email(session, email)
    if owner is not None and owner.lower() != username:
        return email_taken
    user.email = email
    # Проверка выше не защищает от параллельного запроса с тем же email.
    # Перехватываем только MySQL 1062 (ER_DUP_ENTRY), чтобы не маскировать
    # прочие нарушения целостности БД под 409 Conflict.
    try:
        session.flush()
    except IntegrityError as exc:
        if not is_duplicate_entry_error(exc):
            raise
        return email_taken
    return request_status.Status.ok()


def update_nickname(
    session: Session, username: str, nickname: str
) -> request_status.Status:
    """Обновляет nickname пользователя с проверкой 7-дневного ограничения,
    вечного закрепления ников и записью прежнего написания в name_history.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        nickname: новый nickname.

    Returns:
        `Status`:
            - OK — nickname успешно обновлён (или не изменился).
            - NotFound — пользователь не найден или удалён.
            - TooManyRequests — действует 7-дневное ограничение частоты смены
              (с полем `retry_after >= 1`). Откат транзакции делает API-метод.
            - Conflict — nickname закреплён за другим пользователем (текущим,
              прошлым или удалённым). Откат транзакции делает API-метод.
    """
    username = username.lower()
    # Один SELECT к users загружает строку и сразу проверяет эквивалентность
    # нового и текущего ника по MySQL utf8mb4_0900_ai_ci (включая е/ё и регистр).
    row = (
        session.query(
            scheme.User,
            (scheme.User.nickname == nickname).label("is_same_ci"),
        )
        .where(scheme.User.username == username, scheme.User.is_deleted.is_(False))
        .first()
    )
    if row is None:
        return request_status.not_found("user with username", username)
    user_obj: scheme.User = row[0]
    is_same_ci = bool(row[1])

    # Повторный PATCH с точно таким же nickname — no-op: не пишем в историю и не
    # трогаем 7-дневный таймер (см. decisions/0034-nickname-uniqueness-and-cooldown.md).
    if user_obj.nickname == nickname:
        return request_status.Status.ok()

    # Смена только регистра/диакритики текущего ника не занимает новое имя,
    # поэтому не блокируется 7-дневным таймером и не запускает его.
    if is_same_ci:
        add_if_missing(
            session,
            scheme.UserNameHistory,
            username=username,
            old_name=user_obj.nickname,
        )
        user_obj.nickname = nickname
        session.flush()
        return request_status.Status.ok()

    # Приоритет 429 выше 409: если таймер активен, сразу сообщаем время ожидания,
    # не заставляя пользователя перебирать свободные варианты впустую.
    now_ms = round(time.time() * 1000)
    available_at = user_obj.nickname_change_available_at
    if available_at is not None and now_ms < available_at:
        retry_after = (available_at - now_ms + 999) // 1000
        return request_status.Status.error(
            request_status.ErrorType.TooManyRequests,
            "Nickname can only be changed once every 7 days",
            retry_after=retry_after,
        )

    nickname_taken = request_status.Status.error(
        request_status.ErrorType.Conflict,
        f"User with nickname {nickname} already exists",
    )
    owner = (
        session.query(scheme.UserNickname.username)
        .where(scheme.UserNickname.nickname == nickname)
        .scalar()
    )
    if owner is not None and owner.lower() != username:
        return nickname_taken

    old_nickname = user_obj.nickname
    # При повторной смене на ранее использованный nickname запись в истории уже есть.
    add_if_missing(
        session, scheme.UserNameHistory, username=username, old_name=old_nickname
    )
    user_obj.nickname = nickname
    user_obj.nickname_change_available_at = now_ms + config.nickname_change_cooldown_ms
    # Обновляем users.nickname ДО вставки в user_nicknames: такой же порядок
    # блокировок (users.uq_users_nickname -> user_nicknames.PRIMARY), как в
    # add_user, исключает перекрёстный дедлок 1213 в гонке POST /users vs PATCH.
    try:
        session.flush()
    except IntegrityError as exc:
        if extract_duplicate_key_name(exc) in (
            "users.uq_users_nickname",
            "uq_users_nickname",
        ):
            return nickname_taken
        raise

    if owner is None:
        # Страховка для пользователей, добавленных прямой вставкой (user_row) без
        # add_user: гарантируем закрепление прежнего ника до вставки нового.
        add_if_missing(
            session,
            scheme.UserNickname,
            nickname=old_nickname,
            username=username,
        )
        session.add(scheme.UserNickname(nickname=nickname, username=username))
        try:
            session.flush()
        except IntegrityError as exc:
            if extract_duplicate_key_name(exc) in (
                "user_nicknames.PRIMARY",
                "PRIMARY",
            ):
                return nickname_taken
            raise

    return request_status.Status.ok()


def update_description(
    session: Session, username: str, description: str
) -> request_status.Status:
    """Обновляет описание профиля пользователя.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        description: новое описание.

    Returns:
        `Status`:
            - OK — описание успешно обновлено.
            - NotFound — пользователь не найден.
    """
    username = username.lower()
    user = _get_active_user(session, username)
    if user is None:
        return request_status.not_found("user with username", username)
    user.description = description
    session.flush()
    return request_status.Status.ok()


def update_avatar(
    session: Session, username: str, avatar: str
) -> request_status.Status:
    """Обновляет avatar пользователя.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        avatar: новая ссылка на avatar.

    Returns:
        `Status`:
            - OK — avatar успешно обновлен.
            - NotFound — пользователь не найден.
    """
    username = username.lower()
    user = _get_active_user(session, username)
    if user is None:
        return request_status.not_found("user with username", username)
    user.avatar = avatar
    session.flush()
    return request_status.Status.ok()


def _existing_usernames(
    session: Session, username: str, target_username: str
) -> set[str]:
    """Проверяет существование пары пользователей за один SELECT.

    Используется в операциях с `user_relations`, чтобы не делать два отдельных
    запроса `is_user_not_exist` для `username` и `target_username`.

    Args:
        session: сессия SQLAlchemy.
        username: инициатор операции (в нижнем регистре).
        target_username: целевой пользователь (в нижнем регистре, может быть пустым).

    Returns:
        Множество существующих неудалённых username в нижнем регистре.
    """
    usernames_to_check = (
        [username]
        if not target_username or target_username == username
        else [username, target_username]
    )
    rows = (
        session.query(scheme.User.username)
        .where(
            scheme.User.username.in_(usernames_to_check),
            scheme.User.is_deleted.is_(False),
        )
        .all()
    )
    return {row[0].lower() for row in rows}


def _set_user_relation(
    session: Session,
    username: str,
    target_username: str,
    relation_type: RelationType,
) -> request_status.Status:
    """Создаёт или переключает взаимоисключающую связь пользователя с другим
    пользователем (подписка или блокировка) атомарным UPSERT.

    Args:
        session: сессия SQLAlchemy.
        username: кто меняет связь.
        target_username: целевой пользователь.
        relation_type: целевой тип связи (SUBSCRIPTION или BLACKLIST).

    Returns:
        `Status`: OK (связь установлена), NotFound (username или target_username
        не найден/удалён), Forbidden (target_username == username).
    """
    username = username.lower()
    target_username = target_username.lower()
    existing = _existing_usernames(session, username, target_username)
    if username not in existing:
        return request_status.not_found("user with username", username)
    if target_username == username:
        return request_status.Status.error(
            request_status.ErrorType.Forbidden,
            "User cannot subscribe to or block themselves",
        )
    if not target_username or target_username not in existing:
        return request_status.not_found("user with username", target_username)
    # Единый INSERT ... ON DUPLICATE KEY UPDATE в user_relations гарантирует
    # взаимоисключение подписки и блокировки даже при параллельных запросах
    # (см. decisions/0021-unified-subscription-blacklist-tables.md).
    stmt = mysql_insert(scheme.UserRelation).values(
        username=username,
        target_username=target_username,
        relation_type=relation_type.value,
    )
    stmt = stmt.on_duplicate_key_update(relation_type=stmt.inserted.relation_type)
    session.execute(stmt)
    session.flush()
    return request_status.Status.ok()


def _remove_user_relation(
    session: Session,
    username: str,
    target_username: str,
    relation_type: RelationType,
) -> request_status.Status:
    """Снимает связь пользователя с другим пользователем указанного типа.

    Удаляется только строка с совпадающим `relation_type`: противоположная связь
    не затрагивается. Отсутствие связи (включая вызов на самого себя) ошибкой не
    считается (см. decisions/0024-subscriptions-and-blacklists-rest-api.md).

    Args:
        session: сессия SQLAlchemy.
        username: кто снимает связь.
        target_username: целевой пользователь.
        relation_type: удаляемый тип связи (SUBSCRIPTION или BLACKLIST).

    Returns:
        `Status`: OK (связь снята или её не было) или NotFound (username либо
        target_username не найден/удалён).
    """
    username = username.lower()
    target_username = target_username.lower()
    existing = _existing_usernames(session, username, target_username)
    if username not in existing:
        return request_status.not_found("user with username", username)
    if not target_username or target_username not in existing:
        return request_status.not_found("user with username", target_username)
    session.query(scheme.UserRelation).where(
        scheme.UserRelation.username == username,
        scheme.UserRelation.target_username == target_username,
        scheme.UserRelation.relation_type == relation_type.value,
    ).delete()
    session.flush()
    return request_status.Status.ok()


def _set_tag_relation(
    session: Session,
    username: str,
    tag_name: str,
    relation_type: RelationType,
) -> request_status.Status:
    """Создаёт или переключает взаимоисключающую связь пользователя с тегом
    (подписка или блокировка) атомарным UPSERT.

    Args:
        session: сессия SQLAlchemy.
        username: кто меняет связь.
        tag_name: имя тега.
        relation_type: целевой тип связи (SUBSCRIPTION или BLACKLIST).

    Returns:
        `Status`: OK (связь установлена) или NotFound (username не найден).
    """
    username = username.lower()
    if is_user_not_exist(session=session, username=username):
        return request_status.not_found("user with username", username)
    stmt = mysql_insert(scheme.TagRelation).values(
        username=username, tag_name=tag_name, relation_type=relation_type.value
    )
    stmt = stmt.on_duplicate_key_update(relation_type=stmt.inserted.relation_type)
    session.execute(stmt)
    session.flush()
    return request_status.Status.ok()


def _remove_tag_relation(
    session: Session,
    username: str,
    tag_name: str,
    relation_type: RelationType,
) -> request_status.Status:
    """Снимает связь пользователя с тегом указанного типа.

    Удаляется только строка с совпадающим `relation_type`: противоположная связь
    не затрагивается. Отсутствие связи ошибкой не считается
    (см. decisions/0024-subscriptions-and-blacklists-rest-api.md).

    Args:
        session: сессия SQLAlchemy.
        username: кто снимает связь.
        tag_name: имя тега.
        relation_type: удаляемый тип связи (SUBSCRIPTION или BLACKLIST).

    Returns:
        `Status`: OK (связь снята или её не было) или NotFound (username не найден).
    """
    username = username.lower()
    if is_user_not_exist(session=session, username=username):
        return request_status.not_found("user with username", username)
    session.query(scheme.TagRelation).where(
        scheme.TagRelation.username == username,
        scheme.TagRelation.tag_name == tag_name,
        scheme.TagRelation.relation_type == relation_type.value,
    ).delete()
    session.flush()
    return request_status.Status.ok()


def sub_user(session: Session, username: str, sub: str) -> request_status.Status:
    """Подписывает username на пользователя sub, снимая блокировку sub, если она была.

    Args:
        session: сессия SQLAlchemy.
        username: кто подписывается.
        sub: на кого подписываются.

    Returns:
        `Status`: OK (подписка оформлена), NotFound (username или sub не найден),
        Forbidden (sub == username).
    """
    return _set_user_relation(session, username, sub, RelationType.SUBSCRIPTION)


def unsub_user(session: Session, username: str, sub: str) -> request_status.Status:
    """Снимает подписку username на пользователя sub, не затрагивая блокировку.

    Args:
        session: сессия SQLAlchemy.
        username: кто отписывается.
        sub: от кого отписываются.

    Returns:
        `Status`: OK (подписка снята или её не было) или NotFound (username либо
        sub не найден/удалён).
    """
    return _remove_user_relation(session, username, sub, RelationType.SUBSCRIPTION)


def block_user(
    session: Session, username: str, blocked_user: str
) -> request_status.Status:
    """Блокирует пользователя blocked_user для username, снимая подписку, если она была.

    Args:
        session: сессия SQLAlchemy.
        username: кто блокирует.
        blocked_user: кого блокируют.

    Returns:
        `Status`: OK (блокировка оформлена), NotFound (username или blocked_user
        не найден), Forbidden (blocked_user == username).
    """
    return _set_user_relation(session, username, blocked_user, RelationType.BLACKLIST)


def unblock_user(
    session: Session, username: str, blocked_user: str
) -> request_status.Status:
    """Снимает блокировку пользователя blocked_user для username,
    не затрагивая подписку.

    Args:
        session: сессия SQLAlchemy.
        username: кто снимает блокировку.
        blocked_user: с кого снимают блокировку.

    Returns:
        `Status`: OK (блокировка снята или её не было) или NotFound (username либо
        blocked_user не найден/удалён).
    """
    return _remove_user_relation(
        session, username, blocked_user, RelationType.BLACKLIST
    )


def sub_tag(session: Session, username: str, tag_name: str) -> request_status.Status:
    """Подписывает username на тег tag_name, снимая блокировку тега, если она была.

    Args:
        session: сессия SQLAlchemy.
        username: кто подписывается.
        tag_name: на какой тег подписываются.

    Returns:
        `Status`: OK (подписка оформлена) или NotFound (username не найден).
    """
    return _set_tag_relation(session, username, tag_name, RelationType.SUBSCRIPTION)


def unsub_tag(session: Session, username: str, tag_name: str) -> request_status.Status:
    """Снимает подписку username на тег tag_name, не затрагивая блокировку.

    Args:
        session: сессия SQLAlchemy.
        username: кто отписывается.
        tag_name: от какого тега отписываются.

    Returns:
        `Status`: OK (подписка снята или её не было) или NotFound (username не найден).
    """
    return _remove_tag_relation(session, username, tag_name, RelationType.SUBSCRIPTION)


def block_tag(session: Session, username: str, tag_name: str) -> request_status.Status:
    """Блокирует тег tag_name для username, снимая подписку на тег, если она была.

    Args:
        session: сессия SQLAlchemy.
        username: кто блокирует.
        tag_name: какой тег блокируют.

    Returns:
        `Status`: OK (блокировка оформлена) или NotFound (username не найден).
    """
    return _set_tag_relation(session, username, tag_name, RelationType.BLACKLIST)


def unblock_tag(
    session: Session, username: str, tag_name: str
) -> request_status.Status:
    """Снимает блокировку тега tag_name для username,
    не затрагивая подписку.

    Args:
        session: сессия SQLAlchemy.
        username: кто снимает блокировку.
        tag_name: с какого тега снимают блокировку.

    Returns:
        `Status`: OK (блокировка снята или её не было) или NotFound
        (username не найден).
    """
    return _remove_tag_relation(session, username, tag_name, RelationType.BLACKLIST)


@overload
def get_rating(
    session: Session, username: str, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, int | None]: ...


@overload
def get_rating(
    session: Session, username: str, *, check_exists: Literal[False]
) -> tuple[request_status.Status, int]: ...


def get_rating(
    session: Session, username: str, *, check_exists: bool = True
) -> tuple[request_status.Status, int | None]:
    """Вычисляет рейтинг пользователя по лайкам/дизлайкам его статей и комментариев.
    Удалённые статьи и комментарии, включая комментарии удалённых статей, не считаются.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        check_exists: проверять ли существование пользователя (можно отключить,
            если вызывающий уже проверил его в текущей транзакции).

    Returns:
        Кортеж (`Status`, int):
            - OK и рейтинг — если пользователь найден.
            - NotFound и `None` — если пользователь не найден.
    """
    username = username.lower()
    if check_exists and is_user_not_exist(session=session, username=username):
        return request_status.not_found("user with username", username), None
    # Считаем обе составляющие рейтинга (по статьям и комментариям) одним SELECT
    # с двумя скалярными подзапросами через JOIN + условный COUNT: не гоняем
    # списки id между MySQL и Python, не строим IN (...), обходимся без COALESCE
    # и получаем оба значения на одном MVCC-снимке даже под READ COMMITTED
    # (см. decisions/0002, 0005, 0026).
    # `== false()`, а не `.is_(False)`: в MySQL 8 `IS false` не позволяет
    # использовать вторую колонку составных индексов
    # `ix_articles_author_username_is_deleted_creation_date_id` и
    # `ix_comments_author_username_is_deleted_article_id` для ref-поиска.
    article_rating = (
        select(
            func.count(
                case(
                    (
                        scheme.ArticleReaction.reaction_type == ReactionType.LIKE.value,
                        1,
                    )
                )
            )
            - func.count(
                case(
                    (
                        scheme.ArticleReaction.reaction_type
                        == ReactionType.DISLIKE.value,
                        1,
                    )
                )
            )
        )
        .select_from(scheme.Article)
        .join(
            scheme.ArticleReaction,
            scheme.ArticleReaction.article_id == scheme.Article.id,
        )
        .where(
            scheme.Article.author_username == username,
            scheme.Article.is_deleted == false(),
        )
        .scalar_subquery()
    )
    comment_rating = (
        select(
            func.count(
                case(
                    (
                        scheme.CommentReaction.reaction_type == ReactionType.LIKE.value,
                        1,
                    )
                )
            )
            - func.count(
                case(
                    (
                        scheme.CommentReaction.reaction_type
                        == ReactionType.DISLIKE.value,
                        1,
                    )
                )
            )
        )
        .select_from(scheme.Comment)
        .join(scheme.Article, scheme.Comment.article_id == scheme.Article.id)
        .join(
            scheme.CommentReaction,
            scheme.CommentReaction.comment_id == scheme.Comment.id,
        )
        .where(
            scheme.Comment.author_username == username,
            scheme.Comment.is_deleted == false(),
            scheme.Article.is_deleted == false(),
        )
        .scalar_subquery()
    )
    row = session.execute(select(article_rating, comment_rating)).one()
    return (
        request_status.Status.ok(),
        int(row[0]) + int(row[1]),
    )


def get_scalar_fields(
    session: Session, username: str, fields: Sequence[str]
) -> tuple[request_status.Status, dict[str, object] | None]:
    """Проверяет существование пользователя и за один SELECT читает запрошенные
    скалярные колонки таблицы `users` (без `password` и ненужных полей).

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        fields: имена скалярных полей (`avatar`, `nickname`, `email`,
            `description`, `creation_date`). При пустом списке выполняется
            только проверка существования по `users.username`.

    Returns:
        Кортеж (`Status`, dict):
            - OK и словарь `{имя_поля: значение}` — если пользователь найден.
            - NotFound и `None` — если пользователь не найден или удалён.
    """
    username = username.lower()
    selected = [name for name in dict.fromkeys(fields) if name in _USER_SCALAR_COLUMNS]
    columns: list[_UserScalarColumn] = [
        scheme.User.username,
        *(_USER_SCALAR_COLUMNS[name] for name in selected),
    ]
    row = (
        session.query(*columns)
        .where(scheme.User.username == username, scheme.User.is_deleted.is_(False))
        .first()
    )
    if row is None:
        return request_status.not_found("user with username", username), None
    values: dict[str, object] = {
        name: row[idx] for idx, name in enumerate(selected, start=1)
    }
    if "nickname_change_available_at" in values:
        available_at = values["nickname_change_available_at"]
        if isinstance(available_at, int) and available_at <= round(time.time() * 1000):
            values["nickname_change_available_at"] = None
    return request_status.Status.ok(), values


def _get_user_list_field(
    session: Session,
    username: str,
    column: InstrumentedAttribute[_T],
    where_column: InstrumentedAttribute[str],
    relation_type: RelationType | None = None,
    type_column: InstrumentedAttribute[str] | None = None,
    *,
    check_exists: bool = True,
) -> tuple[request_status.Status, list[_T] | None]:
    """Возвращает список значений одной колонки таблицы, связанной с пользователем.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        column: колонка со значениями для выборки (например, TagRelation.tag_name).
        where_column: колонка связанной таблицы с username для фильтрации.
        relation_type: опциональный фильтр по типу связи.
        type_column: колонка типа связи для фильтрации по relation_type.
        check_exists: проверять ли существование пользователя.

    Returns:
        Кортеж (`Status`, list):
            - OK и список значений — если пользователь найден.
            - NotFound и `None` — если пользователь не найден.
    """
    if (relation_type is None) != (type_column is None):
        raise ValueError("Specify both relation_type and type_column or neither")
    username = username.lower()
    if check_exists and is_user_not_exist(session=session, username=username):
        return request_status.not_found("user with username", username), None
    query = session.query(column).where(where_column == username)
    if relation_type is not None and type_column is not None:
        query = query.where(type_column == relation_type.value)
    rows = query.all()
    return request_status.Status.ok(), [row[0] for row in rows]


@overload
def get_name_history(
    session: Session, username: str, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, list[str] | None]: ...


@overload
def get_name_history(
    session: Session, username: str, *, check_exists: Literal[False]
) -> tuple[request_status.Status, list[str]]: ...


def get_name_history(
    session: Session, username: str, *, check_exists: bool = True
) -> tuple[request_status.Status, list[str] | None]:
    """Возвращает историю nickname пользователя.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        check_exists: проверять ли существование пользователя.

    Returns:
        Кортеж (`Status`, list[str]):
            - OK и список прошлых nickname без текущего, если только пользователь
              не вернулся к одному из них, — если пользователь найден.
            - NotFound и `None` — если пользователь не найден.
    """
    return _get_user_list_field(
        session,
        username,
        scheme.UserNameHistory.old_name,
        scheme.UserNameHistory.username,
        check_exists=check_exists,
    )


@overload
def get_sub_user(
    session: Session, username: str, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, list[str] | None]: ...


@overload
def get_sub_user(
    session: Session, username: str, *, check_exists: Literal[False]
) -> tuple[request_status.Status, list[str]]: ...


def get_sub_user(
    session: Session, username: str, *, check_exists: bool = True
) -> tuple[request_status.Status, list[str] | None]:
    """Возвращает username'ы, на которых подписан пользователь.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        check_exists: проверять ли существование пользователя.

    Returns:
        Кортеж (`Status`, list[str]):
            - OK и список username'ов — если пользователь найден.
            - NotFound и `None` — если пользователь не найден.
    """
    status, users = _get_user_list_field(
        session,
        username,
        scheme.UserRelation.target_username,
        scheme.UserRelation.username,
        RelationType.SUBSCRIPTION,
        scheme.UserRelation.relation_type,
        check_exists=check_exists,
    )
    if status.is_error or users is None:
        return status, None
    return status, [name.lower() for name in users]


@overload
def get_blacklist_user(
    session: Session, username: str, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, list[str] | None]: ...


@overload
def get_blacklist_user(
    session: Session, username: str, *, check_exists: Literal[False]
) -> tuple[request_status.Status, list[str]]: ...


def get_blacklist_user(
    session: Session, username: str, *, check_exists: bool = True
) -> tuple[request_status.Status, list[str] | None]:
    """Возвращает username'ы, заблокированные пользователем.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        check_exists: проверять ли существование пользователя.

    Returns:
        Кортеж (`Status`, list[str]):
            - OK и список username'ов — если пользователь найден.
            - NotFound и `None` — если пользователь не найден.
    """
    status, users = _get_user_list_field(
        session,
        username,
        scheme.UserRelation.target_username,
        scheme.UserRelation.username,
        RelationType.BLACKLIST,
        scheme.UserRelation.relation_type,
        check_exists=check_exists,
    )
    if status.is_error or users is None:
        return status, None
    return status, [name.lower() for name in users]


@overload
def get_sub_tag(
    session: Session, username: str, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, list[str] | None]: ...


@overload
def get_sub_tag(
    session: Session, username: str, *, check_exists: Literal[False]
) -> tuple[request_status.Status, list[str]]: ...


def get_sub_tag(
    session: Session, username: str, *, check_exists: bool = True
) -> tuple[request_status.Status, list[str] | None]:
    """Возвращает теги, на которые подписан пользователь.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        check_exists: проверять ли существование пользователя.

    Returns:
        Кортеж (`Status`, list[str]):
            - OK и список тегов — если пользователь найден.
            - NotFound и `None` — если пользователь не найден.
    """
    return _get_user_list_field(
        session,
        username,
        scheme.TagRelation.tag_name,
        scheme.TagRelation.username,
        RelationType.SUBSCRIPTION,
        scheme.TagRelation.relation_type,
        check_exists=check_exists,
    )


@overload
def get_blacklist_tag(
    session: Session, username: str, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, list[str] | None]: ...


@overload
def get_blacklist_tag(
    session: Session, username: str, *, check_exists: Literal[False]
) -> tuple[request_status.Status, list[str]]: ...


def get_blacklist_tag(
    session: Session, username: str, *, check_exists: bool = True
) -> tuple[request_status.Status, list[str] | None]:
    """Возвращает теги, заблокированные пользователем.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        check_exists: проверять ли существование пользователя.

    Returns:
        Кортеж (`Status`, list[str]):
            - OK и список тегов — если пользователь найден.
            - NotFound и `None` — если пользователь не найден.
    """
    return _get_user_list_field(
        session,
        username,
        scheme.TagRelation.tag_name,
        scheme.TagRelation.username,
        RelationType.BLACKLIST,
        scheme.TagRelation.relation_type,
        check_exists=check_exists,
    )


def _get_relation_pair(
    session: Session,
    username: str,
    target_column: InstrumentedAttribute[str],
    owner_column: InstrumentedAttribute[str],
    type_column: InstrumentedAttribute[str],
    *,
    lowercase_values: bool = False,
    check_exists: bool = True,
) -> tuple[request_status.Status, tuple[list[str], list[str]] | None]:
    """Читает взаимоисключающие подписки и блокировки пользователя за один SELECT.

    Единый запрос по таблице связей (`user_relations` или `tag_relations`)
    выполняется в одном MVCC-снимке под READ COMMITTED, поэтому параллельное
    переключение связи не может поместить одну цель в оба списка.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        target_column: колонка цели (`target_username` или `tag_name`).
        owner_column: колонка владельца связи (`username`).
        type_column: колонка типа связи (`relation_type`).
        lowercase_values: приводить ли значения к нижнему регистру (для username).
        check_exists: проверять ли существование пользователя.

    Returns:
        Кортеж (`Status`, `(subscriptions, blocked)`):
            - OK и пара непересекающихся списков — если пользователь найден.
            - NotFound и `None` — если пользователь не найден.
    """
    username = username.lower()
    if check_exists and is_user_not_exist(session=session, username=username):
        return request_status.not_found("user with username", username), None
    # Классификация relation_type выполняется в SQL по collation колонки,
    # чтобы парное чтение всегда совпадало с одиночными фильтрами и
    # article_feed.apply_exclude_filters (в том числе на унаследованной
    # CI-схеме до её обновления).
    rows = (
        session.query(
            target_column,
            type_column == RelationType.SUBSCRIPTION.value,
            type_column == RelationType.BLACKLIST.value,
        )
        .where(owner_column == username)
        .all()
    )
    subscriptions: list[str] = []
    blocked: list[str] = []
    for raw_target, is_subscription, is_blacklist in rows:
        target = raw_target.lower() if lowercase_values else raw_target
        if bool(is_subscription):
            subscriptions.append(target)
        elif bool(is_blacklist):
            blocked.append(target)
    return request_status.Status.ok(), (subscriptions, blocked)


@overload
def get_user_relations(
    session: Session, username: str, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, tuple[list[str], list[str]] | None]: ...


@overload
def get_user_relations(
    session: Session, username: str, *, check_exists: Literal[False]
) -> tuple[request_status.Status, tuple[list[str], list[str]]]: ...


def get_user_relations(
    session: Session, username: str, *, check_exists: bool = True
) -> tuple[request_status.Status, tuple[list[str], list[str]] | None]:
    """Возвращает согласованную пару `(sub_users, blocked_users)` за один SELECT.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        check_exists: проверять ли существование пользователя.

    Returns:
        Кортеж (`Status`, `(sub_users, blocked_users)`):
            - OK и пара списков username в нижнем регистре — если пользователь найден.
            - NotFound и `None` — если пользователь не найден.
    """
    return _get_relation_pair(
        session,
        username,
        scheme.UserRelation.target_username,
        scheme.UserRelation.username,
        scheme.UserRelation.relation_type,
        lowercase_values=True,
        check_exists=check_exists,
    )


@overload
def get_tag_relations(
    session: Session, username: str, *, check_exists: Literal[True] = True
) -> tuple[request_status.Status, tuple[list[str], list[str]] | None]: ...


@overload
def get_tag_relations(
    session: Session, username: str, *, check_exists: Literal[False]
) -> tuple[request_status.Status, tuple[list[str], list[str]]]: ...


def get_tag_relations(
    session: Session, username: str, *, check_exists: bool = True
) -> tuple[request_status.Status, tuple[list[str], list[str]] | None]:
    """Возвращает согласованную пару `(sub_tags, blocked_tags)` за один SELECT.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.
        check_exists: проверять ли существование пользователя.

    Returns:
        Кортеж (`Status`, `(sub_tags, blocked_tags)`):
            - OK и пара списков тегов — если пользователь найден.
            - NotFound и `None` — если пользователь не найден.
    """
    return _get_relation_pair(
        session,
        username,
        scheme.TagRelation.tag_name,
        scheme.TagRelation.username,
        scheme.TagRelation.relation_type,
        check_exists=check_exists,
    )


def author_preview(
    *,
    username: str,
    nickname: str,
    avatar: str | None,
    description: str | None,
    is_deleted: bool,
) -> dict[str, object]:
    """Собирает словарь превью автора для статей и комментариев.

    Для мягко удалённого аккаунта отдаёт только `{"is_deleted": True}` без
    раскрытия `username` и прочих полей профиля (см.
    decisions/0005-soft-delete.md).

    Args:
        username: имя пользователя.
        nickname: отображаемое имя.
        avatar: ссылка на аватар или `None`.
        description: описание профиля или `None`.
        is_deleted: мягко ли удалён аккаунт.

    Returns:
        Словарь превью для активного пользователя или `{"is_deleted": True}`.
    """
    if is_deleted:
        return {"is_deleted": True}
    return {
        "avatar": avatar,
        "nickname": nickname,
        "description": description,
        "username": username.lower(),
        "is_deleted": False,
    }


def preview(
    session: Session, username: str
) -> tuple[request_status.Status, dict[str, object] | None]:
    """Собирает краткое превью пользователя (avatar, nickname, description, username).

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя.

    Returns:
        Кортеж (`Status`, dict):
            - OK и превью — если пользователь найден.
            - OK и {"is_deleted": True} — если аккаунт удалён: его статьи и
              комментарии остаются видны, но данных аккаунта в них быть не должно.
            - NotFound и `None` — если пользователь не найден.
    """
    username = username.lower()
    row = (
        session.query(
            scheme.User.avatar,
            scheme.User.nickname,
            scheme.User.description,
            scheme.User.username,
            scheme.User.is_deleted,
        )
        .where(scheme.User.username == username)
        .first()
    )
    if row is None:
        return request_status.not_found("user with username", username), None
    return request_status.Status.ok(), author_preview(
        username=row.username,
        nickname=row.nickname,
        avatar=row.avatar,
        description=row.description,
        is_deleted=row.is_deleted,
    )
