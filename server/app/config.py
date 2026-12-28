"""
Этот файл служит для хранения конфигурации сервера: путей к логам, времени жизни
токенов авторизации и маппинга режимов окружения на переменные URL БД.
"""

import os

DB_MODE_ENV_VARS: dict[str, str] = {
    "production": "MVP_DB_URL_PRODUCTION",
    "test": "MVP_DB_URL_TEST",
}


def resolve_db_url(mode: str = "production", *, mode_label: str = "mode") -> str:
    """Возвращает URL подключения к БД для выбранного режима окружения.

    Args:
        mode: режим окружения (`"production"` или `"test"`).
        mode_label: подпись параметра режима для текста ошибки `ValueError`.

    Returns:
        Строка подключения SQLAlchemy из соответствующей переменной окружения.

    Raises:
        ValueError: если передан неизвестный режим.
        RuntimeError: если целевая переменная окружения не задана или пуста.
    """
    env_name = DB_MODE_ENV_VARS.get(mode)
    if env_name is None:
        raise ValueError(f"Unsupported {mode_label}: {mode!r}")

    url = os.getenv(env_name)
    if not url:
        raise RuntimeError(f"{env_name} is not set")
    return url


class DynamicPath:
    """Путь относительно текущей рабочей директории, вычисляемый в `path`."""

    def __init__(self, *args: str) -> None:
        """Сохраняет сегменты пути для дальнейшей сборки в path.

        Args:
            *args: сегменты пути.

        Returns:
            None
        """
        self.parts = args

    @property
    def path(self) -> str:
        """Собирает абсолютный путь из текущей директории и сегментов.

        Args:
            None

        Returns:
            Абсолютный путь (str).
        """
        return os.path.join(os.getcwd(), *self.parts)


log_server_api = DynamicPath("log", "server_api.log")

# Время жизни токенов авторизации, мс (см. db/auth.py). access — короткий,
# летает в каждом запросе; refresh — длинный, но с ротацией при каждом
# использовании (см. AccessToken/RefreshToken в db/scheme/).
access_token_lifetime_ms = 60 * 60 * 1000  # 1 час
refresh_token_lifetime_ms = 30 * 24 * 60 * 60 * 1000  # 30 дней

# Минимальный интервал между сменами nickname на другой, мс (защита от массовой
# скупки вечно закрепляемых имён, см.
# decisions/0034-nickname-uniqueness-and-cooldown.md).
nickname_change_cooldown_ms = 7 * 24 * 60 * 60 * 1000  # 7 дней
