"""
Утилиты проверки текстовых инвариантов (UTF-8 без суррогатов, запрет NUL,
проверка на видимые символы, лимит глубины JSON, запрет non-finite float)
и построения ошибок неизвестных полей/лишних контейнеров.
"""

from __future__ import annotations

import json
import math
import unicodedata

from flask import request

# Максимальная глубина вложенности JSON-структур (dict/list) на входе API.
# 64 уровней с запасом хватает для любых блоков редактора статей, но при этом
# гарантированно ниже лимитов рекурсии `pydantic_core` (~128–255) и `json.dumps`
# в Python, поэтому принятый JSON безопасно сериализуется в БД и при отдаче.
MAX_JSON_DEPTH = 64

_BLANK_CATEGORIES = {"Zs", "Zl", "Zp", "Cc", "Cf"}
_INVISIBLE_CHARS = (
    set("\u034f\u115f\u1160\u17b4\u17b5\u180b\u180c\u180d\u180f\u2800\u3164\uffa0")
    | {chr(code) for code in range(0xFE00, 0xFE10)}
    | {chr(code) for code in range(0xE0100, 0xE01F0)}
)


def _contains_nul(value: object) -> bool:
    """Итеративно проверяет наличие NUL-байта (`\\x00`) в значении и его элементах."""
    # Явный стек вместо рекурсии: глубоко вложенный JSON от клиента не должен
    # приводить к 500 RecursionError.
    stack: list[object] = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            if "\x00" in current:
                return True
        elif isinstance(current, list):
            stack.extend(current)
        elif isinstance(current, dict):
            for key, item in current.items():
                stack.append(key)
                stack.append(item)
    return False


def exceeds_max_depth(value: object, max_depth: int = MAX_JSON_DEPTH) -> bool:
    """Итеративно проверяет, превышает ли вложенность контейнеров `max_depth`."""
    stack: list[tuple[object, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if isinstance(current, list):
            next_depth = depth + 1
            if next_depth > max_depth:
                return True
            for item in current:
                if isinstance(item, list | dict):
                    stack.append((item, next_depth))
        elif isinstance(current, dict):
            next_depth = depth + 1
            if next_depth > max_depth:
                return True
            for item in current.values():
                if isinstance(item, list | dict):
                    stack.append((item, next_depth))
    return False


def contains_non_finite_float(value: object) -> bool:
    """Итеративно проверяет наличие `NaN`, `Infinity` или `-Infinity` в структуре."""
    # Стандарт JSON (RFC 8259) и `JSON.parse()` в браузерах не допускают
    # non-finite float, но `json.loads` в Python принимает их по умолчанию.
    stack: list[object] = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                return True
        elif isinstance(current, list):
            stack.extend(current)
        elif isinstance(current, dict):
            for key, item in current.items():
                stack.append(key)
                stack.append(item)
    return False


def serialize_valid_json(value: object) -> tuple[str, int] | None:
    """Проверяет текстовые инварианты и один раз сериализует значение в JSON.

    Возвращает кортеж `(json_str, utf8_byte_length)` в том же формате, в каком
    `dict`-поля сохраняются в БД (`ensure_ascii=False, allow_nan=False`), либо
    `None`, если значение содержит NUL-байт, non-finite float, некорректный
    UTF-8 (суррогаты) или превышает лимит рекурсии.
    """
    # `allow_nan=False` в `json.dumps` сам отвергает NaN/Infinity/-Infinity
    # (включая float-ключи) через ValueError, поэтому повторный Python-обход
    # `contains_non_finite_float` здесь не нужен.
    if _contains_nul(value):
        return None
    try:
        serialized = json.dumps(value, ensure_ascii=False, allow_nan=False)
        encoded = serialized.encode("utf8")
    except (UnicodeEncodeError, ValueError, RecursionError):
        return None
    return serialized, len(encoded)


def is_valid_text(value: object) -> bool:
    """Проверяет отсутствие NUL-байт, non-finite float и корректность UTF-8."""
    if isinstance(value, str):
        if "\x00" in value:
            return False
        try:
            value.encode("utf8")
        except UnicodeEncodeError:
            return False
        return True
    return serialize_valid_json(value) is not None


def contains_invalid_text(value: object) -> bool:
    """Итеративно проверяет, содержит ли структура строку с NUL или суррогатами.

    В отличие от `is_valid_text`, не вызывает `json.dumps`, поэтому безопасно
    работает на списках с произвольными Python-объектами (например, `Enum`)
    и покрывает вложенные `list[list[str]]` и `list[dict[str, JsonValue]]`.
    """
    stack: list[object] = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            if not is_valid_text(current):
                return True
        elif isinstance(current, list):
            stack.extend(current)
        elif isinstance(current, dict):
            for key, item in current.items():
                stack.append(key)
                stack.append(item)
    return False


def _is_invisible_or_blank_char(char: str) -> bool:
    """Проверяет, является ли символ пробельным, управляющим или заполнителем."""
    return char in _INVISIBLE_CHARS or unicodedata.category(char) in _BLANK_CATEGORIES


def is_blank(value: object) -> bool:
    """Проверяет, выглядит ли строка или словарь как пустота."""
    if isinstance(value, dict):
        return not value
    if not isinstance(value, str):
        return False
    return all(_is_invisible_or_blank_char(char) for char in value)


def has_edge_whitespace(value: str) -> bool:
    """Проверяет, начинается или заканчивается ли строка пробельным/невидимым символом.

    Использует ту же классификацию символов, что и `is_blank`, чтобы MySQL
    (`utf8mb4_0900_ai_ci`, правило `NO PAD`) не хранил визуально одинаковые
    теги вроде `"RPG"` и `"RPG "` / `"RPG\\u200b"` как разные ключи.
    См. decisions/0007-input-rules.md.
    """
    if not value:
        return False
    return _is_invisible_or_blank_char(value[0]) or _is_invisible_or_blank_char(
        value[-1]
    )


def escape_pointer_segment(segment: str) -> str:
    """Экранирует сегмент JSON Pointer согласно RFC 6901."""
    return segment.replace("~", "~0").replace("/", "~1")


def unknown_field_error(key: str, *, prefix: str = "") -> dict[str, str]:
    """Строит ошибку валидации для неизвестного поля запроса."""
    if not is_valid_text(key):
        return {
            "pointer": "",
            "detail": "unknown field name must be valid Unicode text",
        }
    escaped = escape_pointer_segment(key)
    return {"pointer": f"{prefix}/{escaped}", "detail": "unknown field"}


def unknown_query_errors() -> list[dict[str, str]]:
    """Возвращает ошибки для всех query-параметров, когда метод их не принимает."""
    return [unknown_field_error(name) for name in request.args]


def unexpected_body_errors() -> list[dict[str, str]]:
    """Возвращает ошибки для тела запроса, когда метод не принимает тело."""
    if not request.get_data():
        return []
    try:
        body = request.get_json(silent=True)
    except RecursionError:
        return [{"pointer": "", "detail": "request body is not allowed"}]
    if isinstance(body, dict) and body:
        return [unknown_field_error(str(key)) for key in body]
    return [{"pointer": "", "detail": "request body is not allowed"}]
