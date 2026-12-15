"""
Этот файл служит для хранения записи строк-связей, общей для пользователей, статей и
комментариев: в этих таблицах весь первичный ключ составлен из значений строки, поэтому
повторная вставка означает, что нужное состояние уже достигнуто.
"""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import scheme

# Код ошибки MySQL ER_DUP_ENTRY (нарушение PRIMARY KEY / UNIQUE).
MYSQL_ER_DUP_ENTRY = 1062


def is_duplicate_entry_error(exc: IntegrityError) -> bool:
    """Проверяет, что IntegrityError вызван именно дубликатом ключа MySQL (1062).

    Драйвер mysqlclient передаёт в exc.orig.args кортеж (errno, message). Проверка
    кода не позволяет маскировать нарушения FOREIGN KEY (1452), CHECK (3819) или
    NOT NULL (1048) под безобидный дубликат.

    Args:
        exc: перехваченное исключение SQLAlchemy IntegrityError.

    Returns:
        `True`, если исходная ошибка MySQL имеет код 1062 (ER_DUP_ENTRY).
    """
    orig = exc.orig
    if orig is None or not orig.args:
        return False
    code: object = orig.args[0]
    return isinstance(code, int) and code == MYSQL_ER_DUP_ENTRY


def add_if_missing(session: Session, model: type, **columns: str | int) -> None:
    """Добавляет строку таблицы со связью или историей, если её ещё нет.

    Для клиента повтор не ошибка: PUT и PATCH описывают нужное состояние, и оно уже
    достигнуто. Проверки перед вставкой мало: параллельный запрос может вставить ту же
    строку между проверкой и записью, и тогда конфликт вернул бы клиенту 500.

    Вставка идёт в точке сохранения: сбой обычного flush откатил бы всю транзакцию
    вместе с остальными изменениями запроса, а значит нарушил бы атомарность метода
    (см. decisions/0009-api-atomicity.md). Подавляется только MySQL-код 1062
    (ER_DUP_ENTRY); прочие IntegrityError (например, нарушение FOREIGN KEY 1452 или
    CHECK 3819) пробрасываются наверх, чтобы не маскировать реальные сбои целостности.

    Args:
        session: сессия SQLAlchemy.
        model: класс таблицы из scheme.
        **columns: значения всех колонок первичного ключа.

    Returns:
        None
    """
    if session.query(model).filter_by(**columns).first() is not None:
        return
    try:
        with session.begin_nested():
            session.add(model(**columns))
    except IntegrityError as exc:
        if not is_duplicate_entry_error(exc):
            raise


def lock_user(session: Session, username: str) -> None:
    """Блокирует строку пользователя до конца транзакции (FOR UPDATE).

    Используется для сериализации операций контура Auth и безопасности аккаунта
    (refresh, logout, logout-all, обновление профиля, смена пароля/почты,
    удаление аккаунта; login использует FOR SHARE в user.authenticate).
    При уровне изоляции READ COMMITTED (см. shared.get_session) запрос, дождавшийся
    блокировки, видит актуальные закоммиченные изменения предыдущего запроса.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя, чью строку нужно заблокировать.

    Returns:
        None
    """
    username = username.lower()
    session.query(scheme.User.username).where(
        scheme.User.username == username
    ).with_for_update().first()
