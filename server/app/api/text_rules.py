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
from pydantic_core import SchemaValidator, ValidationError, core_schema

from .errors import read_request_data

# Максимальная глубина вложенности JSON-структур (dict/list) на входе API.
# 64 уровней с запасом хватает для любых блоков редактора статей, но при этом
# гарантированно ниже лимитов рекурсии `pydantic_core` (~128–255) и `json.dumps`
# в Python, поэтому принятый JSON безопасно сериализуется в БД и при отдаче.
MAX_JSON_DEPTH = 64

# Rust-валидатор синтаксиса JSON-объекта без аллокации Python-дерева:
# `extra_behavior="ignore"` заставляет `pydantic_core` (`jiter`) проверять
# верхнеуровневый `{...}` и синтаксис всех вложенных значений на стороне Rust
# с ~0 байт на Python-куче (без `json.loads` и рекурсивного `JsonValue`).
_JSON_OBJECT_VALIDATOR = SchemaValidator(
    core_schema.typed_dict_schema({}, extra_behavior="ignore"),
)

# Аналогичный Rust-валидатор JSON-массива объектов (`Article.body`): проверяет
# верхнеуровневый `[...]` и синтаксис каждого объекта-блока без аллокации строк
# и полей в Python (возвращает только пустые `{}` по числу блоков).
_JSON_OBJECT_ARRAY_VALIDATOR = SchemaValidator(
    core_schema.list_schema(core_schema.typed_dict_schema({}, extra_behavior="ignore")),
)

# Размер чанка при кодировании больших строк в UTF-8: у UCS-2 строк (кириллица)
# одиночный `str.encode("utf-8")` в CPython резервирует временный буфер 3× длины
# строки; чанкование по 256 КБ удерживает пиковую память на уровне ~2× UTF-8.
_UTF8_ENCODE_CHUNK_CHARS = 262_144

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


def _encode_utf8_chunked(text: str) -> bytes:
    """Кодирует строку в UTF-8 без пикового 3× буфера CPython для UCS-2 строк."""
    if len(text) <= _UTF8_ENCODE_CHUNK_CHARS:
        return text.encode("utf-8")
    return b"".join(
        text[offset : offset + _UTF8_ENCODE_CHUNK_CHARS].encode("utf-8")
        for offset in range(0, len(text), _UTF8_ENCODE_CHUNK_CHARS)
    )


def _count_unescaped_quotes(data: bytes, start: int, end: int) -> int:
    """Считает количество неэкранированных кавычек `"` в срезе `data[start:end]`."""
    quotes = data.count(b'"', start, end)
    escaped = 0
    esc_start = start
    while (esc := data.find(b'\\"', esc_start, end)) != -1:
        # Кавычка экранирована тогда и только тогда, когда перед ней идёт
        # нечётное число подряд идущих обратных слэшей (в т.ч. на границе среза).
        backslashes = 1
        idx = esc - 1
        while idx >= 0 and data[idx] == 92:
            backslashes += 1
            idx -= 1
        if backslashes % 2 == 1:
            escaped += 1
        esc_start = esc + 2
    return quotes - escaped


def _has_bare_non_finite_token(data: bytes) -> bool:
    """Проверяет наличие голых `NaN`/`Infinity` вне JSON-строк в валидном JSON.

    `pydantic_core` при пропуске лишних ключей (`extra_behavior="ignore"`)
    допускает токены `NaN`/`Infinity` в пропущенных значениях, поэтому делаем
    дополнительный O(1)-по-памяти скан подстрок и проверяем чётность
    неэкранированных кавычек только при их наличии.
    """
    positions: list[int] = []
    for token in (b"NaN", b"Infinity"):
        start = 0
        while (pos := data.find(token, start)) != -1:
            positions.append(pos)
            start = pos + len(token)
    if not positions:
        return False
    positions.sort()
    in_string = False
    cursor = 0
    for pos in positions:
        if _count_unescaped_quotes(data, cursor, pos) % 2 == 1:
            in_string = not in_string
        if not in_string:
            return True
        cursor = pos
    return False


def validate_raw_json_object_bytes(raw: object, *, field_name: str) -> bytes:
    """Проверяет сырую JSON-строку из БД как валидный JSON-объект (RFC 8259)
    и возвращает её UTF-8 байты без построения Python-дерева (`json.loads`).

    Используется на горячих путях чтения статей (`GET /articles/{id}`,
    `GET /articles/popular`, `GET /articles/new`, `GET /articles/personal`),
    чтобы гарантированно не отдавать клиенту синтаксически
    битый HTTP JSON при повреждении данных в БД, но при этом не тратить CPU и
    память на десериализацию и повторную сериализацию `article_preview`.

    Args:
        raw: сырая строка JSON из БД (`SerializedJson`).
        field_name: имя поля для диагностического сообщения исключения.

    Returns:
        Валидные UTF-8 байты JSON-объекта, готовые к прямой вставке в HTTP-ответ.

    Raises:
        TypeError: если значение не является строкой.
        ValueError: если строка не является корректным JSON-объектом по RFC 8259
            (включая `NaN`/`Infinity`, не-объекты, обрезанный JSON или суррогаты).
    """
    if not isinstance(raw, str):
        raise TypeError(f"{field_name} must be a serialized JSON string")
    encoded = _encode_utf8_chunked(raw)
    try:
        _JSON_OBJECT_VALIDATOR.validate_json(encoded)
    except ValidationError as exc:
        raise ValueError(f"{field_name} must be a valid JSON object") from exc
    if _has_bare_non_finite_token(encoded):
        raise ValueError(f"{field_name} must not contain NaN or Infinity")
    return encoded


def validate_raw_json_array_bytes(raw: object, *, field_name: str) -> bytes:
    """Проверяет сырую JSON-строку из БД как валидный JSON-массив объектов
    (RFC 8259) и возвращает её UTF-8 байты без построения Python-дерева.

    Используется для `articles.body` в `GET /articles/{id}`, чтобы встраивать
    уже сериализованный массив блоков напрямую в HTTP-ответ без повторного
    `json.loads`/`json.dumps`.

    Args:
        raw: сырая строка JSON из БД (`SerializedJson`).
        field_name: имя поля для диагностического сообщения исключения.

    Returns:
        Валидные UTF-8 байты JSON-массива объектов, готовые к вставке в ответ.

    Raises:
        TypeError: если значение не является строкой.
        ValueError: если строка не является корректным JSON-массивом объектов
            по RFC 8259 (включая `NaN`/`Infinity`, не-массив или суррогаты).
    """
    if not isinstance(raw, str):
        raise TypeError(f"{field_name} must be a serialized JSON string")
    encoded = _encode_utf8_chunked(raw)
    try:
        _JSON_OBJECT_ARRAY_VALIDATOR.validate_json(encoded)
    except ValidationError as exc:
        raise ValueError(f"{field_name} must be a valid JSON array") from exc
    if _has_bare_non_finite_token(encoded):
        raise ValueError(f"{field_name} must not contain NaN or Infinity")
    return encoded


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
    if not read_request_data():
        return []
    try:
        body = request.get_json(silent=True)
    except RecursionError:
        return [{"pointer": "", "detail": "request body is not allowed"}]
    if isinstance(body, dict) and body:
        return [unknown_field_error(str(key)) for key in body]
    return [{"pointer": "", "detail": "request body is not allowed"}]
