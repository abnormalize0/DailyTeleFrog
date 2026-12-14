---
id: 0115
title: Закрыть латентные пробелы _StrictInputModel и обновить check_endpoint_structure
areas: [api, tests]
date: 2026-12-14
---

# 0115. Закрыть латентные пробелы `_StrictInputModel` и обновить `check_endpoint_structure`

## Задача
Привести реализацию `_StrictInputModel` (`src/api/schemas/base.py`) в полное соответствие с гарантиями `decisions/0025-native-pydantic-and-drop-options-schema.md` до появления более сложных продуктовых схем (`0086`, `0087`, `0005`, `0003`, `0016`), а также доучить e2e-хелпер `tests/helpers.py::check_endpoint_structure` проверять `x-no-edge-whitespace` и удалить из него мёртвые ветки `item_min`.

## Что известно
- В `src/api/schemas/base.py` (зафиксировано также в `issues/REJECT_LOG.md:43-45`):
  1. `ConfigDict` (`:269`) не задаёт `allow_inf_nan=False`, а `_validate_input_invariants` (`:282-296`) проверяет `contains_non_finite_float` только для `list`/`dict` — скалярное поле `float` в будущей схеме пропустит `NaN`/`Infinity`.
  2. `_validate_input_invariants` (`:290-291`) проверяет NUL/суррогаты в `list` только для верхнеуровневых элементов (`isinstance(item, str)`), а `_validate_plain_dict_unicode` (`:321`) пропускает не-`dict` — вложенные `list[list[str]]` / `list[dict[str, JsonValue]]` без `StrictBodyModel` пропустят `\x00`/`\ud800`.
  3. Приведение `list[Enum]` (`:306-310`) выполняется на уровне поля, поэтому при невалидном элементе `loc` не содержит индекса и `src/api/validation.py:118-127, 215-219` (`_allowed_values_for_loc`) возвращает `None`, отдавая `"invalid enum value"` вместо `"must be one of [...]"`.
- В `tests/helpers.py` (`check_endpoint_structure`):
  - `_json_schema_to_field` (`:597-634`), `_apply_list_schema_fields` (`:567-595`) и `_check_field_rules` (`:371-511`) не читают и не проверяют `x-no-edge-whitespace` и `items.x-no-edge-whitespace` из `openapi.json`, хотя эти правила уже используются в `/tags/*`, `POST /articles` и `GET /articles`.
  - Ветки `item_type == "int"` и `item_min` (`:226-230, 250-251, 484-493, 579-580`) — мёртвый код после удаления query-параметра `indexes` в `GET /articles` (`0083`).
- Правка существующего `tests/helpers.py` потребует согласования `ALLOW_TEST_CHANGES_PATHS`.

## Готово, когда
- До правки `src/` воспроизведена Red-фаза TDD unit-тестами в `src/api/tests/test_native_pydantic_validation.py` на скалярный `float` (`NaN`/`Infinity`), вложенный `list[list[str]]` / `list[dict]` с `\x00`/суррогатом и невалидный элемент `list[Enum]` (`"must be one of [...]"`).
- В `_StrictInputModel` (`src/api/schemas/base.py`) задан `allow_inf_nan=False`, закрыта итеративная проверка NUL/суррогатов во вложенных `list` и исправлен маппинг ошибок для `list[Enum]`.
- В `tests/helpers.py::check_endpoint_structure` добавлена проверка `x-no-edge-whitespace` / `items.x-no-edge-whitespace` и удалены мёртвые ветки `item_min`.
- `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` проходят.
