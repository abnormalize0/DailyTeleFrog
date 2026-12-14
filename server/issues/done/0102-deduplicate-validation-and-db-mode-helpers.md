---
id: 0102
title: Устранить дублирующиеся хелперы валидации и режимов БД
areas: [api, db]
date: 2026-12-11
---

# 0102. Устранить дублирующиеся хелперы валидации и режимов БД

## Задача
Свести дублирующиеся источники правды в `src/api/` и `src/db/init_db.py` к единым хелперам и убрать повторяющиеся обходы JSON-дерева при валидации `dict`-полей.

## Что известно
- Снятие обёрток типов дублируется и уже разошлось: `src/api/validation.py::_unwrap_annotation` (строки 61–80, снимает `NewType.__supertype__`, `Annotated`, `Optional`) vs `src/api/schemas/base.py::_unwrap_field_type` (строки 246–261, не снимает `NewType`).
- Экранирование JSON Pointer (RFC 6901) дублируется в `src/api/validation.py::_escape_pointer_segment` (строки 152–154) и `src/api/text_rules.py::unknown_field_error` (строка 166).
- Маппинг режимов БД (`production`/`test` → env var и чтение `os.getenv`) дублируется в `src/api/wsgi.py` (строки 18–42) и `src/db/init_db.py::resolve_db_url` (строки 19–45).
- Списки допустимых `requested_data` полей перечислены дважды (и как `list[str]`, и как `Literal[...]`) в `src/api/schemas/articles.py` (`ARTICLE_DATA_FIELDS` / `ArticleDataField`), `comments.py` (`COMMENT_DATA_FIELDS` / `CommentDataField`) и `users.py` (`USER_DATA_FIELDS` / `UserDataField`).
- Для `dict`-полей вроде `articles.body` (до 16 МБ) обходы `exceeds_max_depth` и `contains_non_finite_float` выполняются трижды: в `_StrictInputModel._validate_input_invariants` (`schemas/base.py:302-306`), в `make_json_object_validator` (`schemas/base.py:187-191`) и внутри `serialize_valid_json` (`text_rules.py:107`).

## Готово, когда
- `_unwrap_annotation` и `escape_pointer_segment` определены в одном месте и переиспользуются без дублирования.
- `src/api/wsgi.py` переиспользует `resolve_db_url` из `src/db/init_db.py` (либо общую функцию в `src/config.py`).
- `ARTICLE_DATA_FIELDS`, `COMMENT_DATA_FIELDS`, `USER_DATA_FIELDS` выводятся из `Literal` (`get_args(...)`) без дублирования строковых списков.
- Избыточные повторные обходы `exceeds_max_depth`/`contains_non_finite_float` на `dict`-полях убраны с сохранением всех существующих текстов ошибок 422.
- `make verify` и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0102-deduplicate-validation-and-db-mode-helpers`
- **Что сделано:**
  - Объединено снятие обёрток типов в `src/api/schemas/base.py::unwrap_annotation` (с поддержкой `NewType`, `Annotated`, `Optional`); удалены дубликаты `_unwrap_field_type` в `schemas/base.py` и `_unwrap_annotation` в `validation.py`.
  - Объединено экранирование сегментов JSON Pointer (RFC 6901) в `src/api/text_rules.py::escape_pointer_segment`; функция переиспользуется в `text_rules.py::unknown_field_error` и `validation.py`.
  - Вынесены `DB_MODE_ENV_VARS` и `resolve_db_url(..., mode_label=...)` в `src/config.py`; `src/api/wsgi.py` и `src/db/init_db.py` переиспользуют их с сохранением прежних текстов ошибок `ValueError`/`RuntimeError`.
  - `ARTICLE_DATA_FIELDS`, `COMMENT_DATA_FIELDS` и `USER_DATA_FIELDS` в `src/api/schemas/{articles,comments,users}.py` выведены из `Literal` через `get_args(...)`.
  - Убраны избыточные повторные обходы `exceeds_max_depth`/`contains_non_finite_float` из `make_json_object_validator` (проверки уже выполняются раньше в `_StrictInputModel._validate_input_invariants`) и `contains_non_finite_float` из `serialize_valid_json` (`json.dumps(..., allow_nan=False)` сам отвергает non-finite float).
  - Добавлены unit-тесты в `src/api/tests/test_deduplicated_helpers.py` (включая подсчёт вызовов без моков через `sys.setprofile` и негативные кейсы).
- **Причины и решения:**
  - `resolve_db_url` размещена в `src/config.py` (а не в `src/db/init_db.py`), чтобы `src/api/wsgi.py` не тянул лишнюю зависимость на `src.db.init_db` / `sqlalchemy.create_engine` и соблюдал однонаправленные границы слоёв; параметр `mode_label` сохраняет обратную совместимость сообщений об ошибках (`Unsupported server_mode` / `Unsupported init_db mode`).
  - В Pydantic v2 model-level `@field_validator("*", mode="before")` (`_StrictInputModel._validate_input_invariants`) гарантированно выполняется до field-level `BeforeValidator` (`make_json_object_validator`), поэтому повторные обходы в `make_json_object_validator` избыточны при условии использования внутри наследников `_StrictInputModel`.
