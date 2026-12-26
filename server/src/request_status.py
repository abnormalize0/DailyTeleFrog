"""
Этот файл служит для хранения доменных статусов операций (`Status`, `StatusType`,
`ErrorType`) без привязки к Flask и HTTP. Маппинг видов ошибок в HTTP-коды и
ответы Problem Details находится на HTTP-слое в `src/api/errors.py`.
"""

import enum


class ErrorType(enum.Enum):
    """Доменные виды ошибок операций.

    HTTP-коды и поля Problem Details (RFC 9457) сопоставляются с ними в
    `src/api/errors.py` (см. decisions/0004-rest-api.md и
    decisions/0011-validation-422-and-pointer-detail.md), чтобы нижние слои
    (`src/db/`, `src/backend.py`) не зависели от веб-фреймворка.
    """

    # Синтаксически некорректный запрос (битый JSON, неверный Content-Type): 400.
    BadRequest = enum.auto()
    # Семантическая ошибка валидации параметров или значений: 422 с массивом errors.
    InvalidParameters = enum.auto()
    InvalidToken = enum.auto()
    # Отдельно от InvalidToken: клиент на invalid-token обновляет токены через
    # /auth/refresh, а неверный пароль при входе так не лечится.
    InvalidCredentials = enum.auto()
    Forbidden = enum.auto()
    NotFound = enum.auto()
    Conflict = enum.auto()
    # Превышение доменного лимита частоты (например, 7-дневный интервал смены
    # nickname, см. decisions/0034-nickname-uniqueness-and-cooldown.md): 429.
    TooManyRequests = enum.auto()
    ServiceUnavailable = enum.auto()
    UnexpectedError = enum.auto()


class StatusType(enum.Enum):
    ERROR = 0
    OK = 1


def _validate_error_item(item: object) -> None:
    """Проверяет формат одного элемента списка `errors` для `InvalidParameters`.

    Args:
        item: элемент списка ошибок полей.

    Returns:
        None
    """
    if not isinstance(item, dict):
        raise TypeError("each item in errors must be a dict")
    if set(item.keys()) != {"pointer", "detail"}:
        raise ValueError("each item in errors must have only 'pointer' and 'detail'")
    if not isinstance(item["pointer"], str) or not isinstance(item["detail"], str):
        raise TypeError("error 'pointer' and 'detail' must be strings")
    if item["pointer"] != "" and not item["pointer"].startswith("/"):
        raise ValueError("error 'pointer' must be '' or start with '/'")
    if not item["detail"].strip():
        raise ValueError("error 'detail' must be a non-empty string")


def _validate_invalid_parameters_errors(errors: object) -> None:
    """Проверяет непустой список ошибок полей для `ErrorType.InvalidParameters`.

    Args:
        errors: список ошибок полей.

    Returns:
        None
    """
    if not isinstance(errors, list):
        raise TypeError("errors must be a list for InvalidParameters")
    if not errors:
        raise ValueError("errors must be non-empty for InvalidParameters")
    for item in errors:
        _validate_error_item(item)


def _validate_error_status(
    error_type: ErrorType | None,
    msg: str | None,
    errors: object,
    retry_after: object,
) -> None:
    """Проверяет инварианты полей для статуса `StatusType.ERROR`.

    Args:
        error_type: вид ошибки.
        msg: текст описания ошибки.
        errors: список ошибок полей (только для `InvalidParameters`).
        retry_after: число секунд до повторной попытки (только для
            `TooManyRequests`, строго положительный `int`).

    Returns:
        None
    """
    if not isinstance(error_type, ErrorType):
        raise TypeError("error_type must be an ErrorType for ERROR status")
    if not isinstance(msg, str):
        raise TypeError("msg must be a str for ERROR status")
    if not msg.strip():
        raise ValueError("msg must be a non-empty string for ERROR status")
    if error_type == ErrorType.InvalidParameters:
        _validate_invalid_parameters_errors(errors)
    elif errors is not None:
        raise ValueError("errors is only allowed for InvalidParameters")
    if retry_after is not None:
        if error_type != ErrorType.TooManyRequests:
            raise ValueError("retry_after is only allowed for TooManyRequests")
        if type(retry_after) is not int:
            raise TypeError("retry_after must be an int")
        if retry_after < 1:
            raise ValueError("retry_after must be >= 1")


class Status:
    def __init__(
        self,
        status_type: StatusType,
        error_type: ErrorType | None = None,
        msg: str | None = None,
        errors: list[dict[str, str]] | None = None,
        retry_after: int | None = None,
    ) -> None:
        """Инициализирует объект статуса операции и проверяет его инварианты.

        Предпочтительнее использовать фабрики `Status.ok()` и `Status.error(...)`.

        Args:
            status_type: `StatusType` — OK или ERROR.
            error_type: `ErrorType`, обязателен при `status_type == StatusType.ERROR`.
            msg: текст про этот конкретный случай, используется при ERROR.
            errors: непустой список неверных полей вида {"pointer", "detail"},
                обязателен для `InvalidParameters` и запрещён (`None`) для
                остальных видов ошибок (см. decisions/0011).
            retry_after: опциональное число секунд (`>= 1`) для заголовка
                `Retry-After`, допустимо только для `ErrorType.TooManyRequests`.

        Returns:
            None
        """
        if not isinstance(status_type, StatusType):
            raise TypeError("status_type must be a StatusType")
        if status_type == StatusType.OK:
            if (
                error_type is not None
                or msg is not None
                or errors is not None
                or retry_after is not None
            ):
                raise ValueError(
                    "OK status must not have error_type, msg, errors, or retry_after"
                )
        else:
            _validate_error_status(error_type, msg, errors, retry_after)

        self._status_type = status_type
        self._error_type = error_type
        self._msg = msg
        self._errors = errors
        self._retry_after = retry_after

    @classmethod
    def ok(cls) -> "Status":
        """Создаёт успешный статус без полей ошибки.

        Args:
            None

        Returns:
            `Status` с типом `StatusType.OK`.
        """
        return cls(StatusType.OK)

    @classmethod
    def error(
        cls,
        error_type: ErrorType,
        msg: str,
        errors: list[dict[str, str]] | None = None,
        retry_after: int | None = None,
    ) -> "Status":
        """Создаёт статус ошибки с обязательными типом и сообщением.

        Args:
            error_type: вид ошибки из таблицы `ErrorType`.
            msg: понятное пользователю описание ошибки (поле `detail`).
            errors: непустой список неверных полей вида {"pointer", "detail"};
                обязателен для `InvalidParameters` и запрещён (`None`) для
                остальных видов ошибок.
            retry_after: опциональное число секунд (`>= 1`) для заголовка
                `Retry-After`, допустимо только для `ErrorType.TooManyRequests`.

        Returns:
            `Status` с типом `StatusType.ERROR`.
        """
        return cls(
            StatusType.ERROR,
            error_type=error_type,
            msg=msg,
            errors=errors,
            retry_after=retry_after,
        )

    @property
    def is_error(self) -> bool:
        """Проверяет, является ли статус ошибкой.

        Args:
            None

        Returns:
            `True`, если статус — ошибка, иначе `False`.
        """
        return self._status_type == StatusType.ERROR

    @property
    def error_type(self) -> ErrorType | None:
        """Возвращает вид ошибки или `None` для успешного статуса.

        Args:
            None

        Returns:
            `ErrorType` при ошибке, иначе `None`.
        """
        return self._error_type

    @property
    def msg(self) -> str | None:
        """Возвращает текст описания ошибки или `None` для успешного статуса.

        Args:
            None

        Returns:
            Строка сообщения при ошибке, иначе `None`.
        """
        return self._msg

    @property
    def errors(self) -> list[dict[str, str]] | None:
        """Возвращает список ошибок полей или `None`.

        Args:
            None

        Returns:
            Список словарей ошибок полей, если передан, иначе `None`.
        """
        return self._errors

    @property
    def retry_after(self) -> int | None:
        """Возвращает число секунд до повторной попытки (`Retry-After`) или `None`.

        Args:
            None

        Returns:
            Целое число секунд (`>= 1`) для `TooManyRequests`, иначе `None`.
        """
        return self._retry_after


def not_found(entity: str, id_value: int | str) -> Status:
    """Строит NotFound-статус для случая, когда сущность не найдена в БД.

    Args:
        entity: описание сущности и поля поиска, например "user with username"
            или "article with id".
        id_value: значение идентификатора, по которому сущность не найдена.

    Returns:
        `Status` с типом ERROR, error_type NotFound и сообщением
        "Cannot find {entity}: {id_value}".
    """
    return Status.error(ErrorType.NotFound, f"Cannot find {entity}: {id_value}")
