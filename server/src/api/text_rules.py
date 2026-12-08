"""
Утилиты проверки текстовых инвариантов (UTF-8 без суррогатов, запрет NUL,
проверка на видимые символы, подсчёт размера в байтах) и построения ошибок
неизвестных полей/лишних контейнеров.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
import math
import re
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


def stored_size(value: object) -> int:
    """Считает размер значения в байтах в том виде, в каком оно попадёт в БД."""
    stored = (
        json.dumps(value, ensure_ascii=False, allow_nan=False)
        if isinstance(value, dict)
        else str(value)
    )
    return len(stored.encode("utf8"))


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
    if _contains_nul(value) or contains_non_finite_float(value):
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


def is_blank(value: object) -> bool:
    """Проверяет, выглядит ли строка или словарь как пустота."""
    if isinstance(value, dict):
        return not value
    if not isinstance(value, str):
        return False
    return all(
        char in _INVISIBLE_CHARS or unicodedata.category(char) in _BLANK_CATEGORIES
        for char in value
    )


def unknown_field_error(key: str) -> dict[str, str]:
    """Строит ошибку валидации для неизвестного поля запроса."""
    if not is_valid_text(key):
        return {
            "pointer": "",
            "detail": "unknown field name must be valid Unicode text",
        }
    return {"pointer": f"/{key}", "detail": "unknown field"}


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


def _check_string_and_bytes(
    value: object,
    extra: Mapping[str, object],
    min_len: int | None,
    max_len: int | None,
    *,
    byte_size: int | None = None,
) -> str | None:
    """Проверяет ограничения длины, пустоты, шаблона и размера в байтах."""
    if (
        max_len is not None
        and isinstance(value, str | list | dict)
        and len(value) > max_len
    ):
        return f"must be at most {max_len} characters"
    if (
        min_len is not None
        and isinstance(value, str | list | dict)
        and len(value) < min_len
    ):
        return f"must be at least {min_len} characters"
    if extra.get("not_blank") and is_blank(value):
        return "must not be blank"
    pattern = extra.get("pattern")
    if (
        isinstance(pattern, str)
        and isinstance(value, str)
        and not re.fullmatch(pattern, value)
    ):
        reason = extra.get("pattern_reason")
        return str(reason) if reason else "invalid format"
    max_bytes = extra.get("max_bytes")
    if isinstance(max_bytes, int):
        actual_bytes = byte_size if byte_size is not None else stored_size(value)
        if actual_bytes > max_bytes:
            return f"must be at most {max_bytes} bytes"
    return None


def _check_list_limits(value: object, extra: Mapping[str, object]) -> str | None:
    """Проверяет ограничения списочных полей (max_items, item_min, item_max_length)."""
    if not isinstance(value, list):
        return None
    if extra.get("item_not_blank") and any(is_blank(item) for item in value):
        return "items must not be blank"
    max_items = extra.get("max_items")
    if isinstance(max_items, int) and len(value) > max_items:
        return f"must contain at most {max_items} items"
    item_min = extra.get("item_min")
    if isinstance(item_min, int) and any(
        isinstance(item, int) and item < item_min for item in value
    ):
        return f"items must be at least {item_min}"
    item_max_len = extra.get("item_max_length")
    if isinstance(item_max_len, int) and any(
        isinstance(item, str) and len(item) > item_max_len for item in value
    ):
        return f"items must be at most {item_max_len} characters"
    item_pattern = extra.get("item_pattern")
    if isinstance(item_pattern, str) and any(
        isinstance(item, str) and not re.fullmatch(item_pattern, item) for item in value
    ):
        reason = extra.get("item_pattern_reason")
        return str(reason) if reason else "invalid item format"
    return None


def check_field_limits(
    value: object,
    extra: Mapping[str, object],
    min_len: int | None = None,
    max_len: int | None = None,
    *,
    byte_size: int | None = None,
) -> str | None:
    """Проверяет все ограничения на значение поля, тип которого уже проверен."""
    err = _check_string_and_bytes(value, extra, min_len, max_len, byte_size=byte_size)
    if err is not None:
        return err
    return _check_list_limits(value, extra)
