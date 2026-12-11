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
