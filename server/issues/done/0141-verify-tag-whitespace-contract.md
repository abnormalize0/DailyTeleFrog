---
id: 0141
title: Проверять ограничения пробелов в тегах по OpenAPI
areas: [tests, api]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-023]
---

# 0141. Проверять ограничения пробелов в тегах по OpenAPI

## Цель

Добавить в контрактные проверки поддержку `x-no-edge-whitespace` для строки и элементов списка.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-023.

`tests/helpers.py:371–511,567–634` пропускает расширение, которое используют операции тегов, публикация статьи и фильтры ленты.

## Инварианты

Проверки контракта охватывают запрет пробелов на краях там, где он объявлен, в том числе у элемента списка.

## Первопричина

При преобразовании свойств схемы и items в описание тестового поля расширение теряется до проверки значения.

## Область изменений

`tests/helpers.py::_json_schema_to_field`, `_apply_list_schema_fields`, `_check_field_rules`, `check_endpoint_structure`. Сверить операции тегов, создание и фильтры статей. ADR 0007, 0025.

## Ограничения

Не менять правила валидации приложения, не распространять ограничение на произвольные строки.

## Критерии приёмки

- [x] AC-01 (AUD-023). Для одиночного тега и элемента списка проверяются левый и правый край, статус 422 и соответствующий указатель с индексом для элемента.
- [x] AC-02 (AUD-023). Внутренний пробел допустим. Поля без расширения не получают дополнительных ограничений.

## Проверочные сценарии

- AC-01. Сформировать из реального OpenAPI проверки строки с пробелом слева и справа. Для списка поместить ошибку во второй элемент и проверить его индекс.
- AC-02. Проверить разрешённый тег с внутренним пробелом и обычную строку без расширения. Сверить, какие сценарии запускает хелпер.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0141-verify-tag-whitespace-contract`.
- **Что сделано:**
  - В `src/api/validation.py::_format_loc_pointer` включён индекс элемента в RFC 6901 JSON Pointer для плоских списков примитивов (`/<field>/<index>`, например `/tags/1`, `/include_tags/1`, `/exclude_tags/1`, `/indexes/0`, `/requested_data/0`) с сохранением формулировок `detail` (`items must ...` / `must contain ...`).
  - В `tests/helpers.py` добавлен перенос `x-no-edge-whitespace` (`no_edge_whitespace` в `_json_schema_to_field`, `item_no_edge_whitespace` в `_apply_list_schema_fields`), построение сценариев `_edge_whitespace_scenarios`, проверка обоих краёв с `422` и точным `pointer` (`/<name>` или `/<name>/1`), а также проверка допустимости внутреннего пробела через `_assert_field_accepted`; все проверки элементов списка переведены на указатели с индексом (`/<name>/0`, `/<name>/1`).
  - Добавлен набор контрактных тестов `tests/test_helpers_contract.py` и обновлены затронутые существующие тесты (`src/api/tests/test_shared.py`, `src/api/tests/test_tag_edge_whitespace.py`, `tests/routes/test_tag_edge_whitespace.py`, `tests/routes/test_articles.py`).
  - Зафиксирован ADR `decisions/0031-list-item-json-pointer-index.md`, актуализированы `decisions/0025-native-pydantic-and-drop-options-schema.md` и `decisions/0011-validation-422-and-pointer-detail.md`.
- **Причины и решения:** при проверке готовности выявлен конфликт между AC-01 («указатель с индексом для элемента») и прежним исключением в ADR 0025 (отбрасывание индекса для плоских списков). По решению пользователя пересмотрен ADR 0025 и принят единый RFC 6901 с индексом элемента ([0031](../../decisions/0031-list-item-json-pointer-index.md)).

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `tests/test_helpers_contract.py::test_helpers_extract_no_edge_whitespace_only_where_declared`, `test_helpers_build_exact_edge_whitespace_scenarios_from_openapi`, `test_list_item_edge_whitespace_pointer_includes_second_element_index` + e2e `check_endpoint_structure` на `/tags/subscription`, `/tags/blacklist`, `/articles` (POST/GET) и `tests/routes/test_tag_edge_whitespace.py` — все `PASSED` в `make test` (`155 passed`). | PASS |
| AC-02 | `tests/test_helpers_contract.py::test_helpers_build_exact_edge_whitespace_scenarios_from_openapi` (`([], [])` для `title`, `include_authors`, `exclude_authors`, `cursor`, `username`, `nickname`, `email`, `description`), `test_inner_space_allowed_and_plain_string_allows_edge_spaces` + `_assert_field_accepted` в `tests/helpers.py` (запрет `400`/`5xx` и отсутствие ошибок по полю при `422`) — `PASSED` в `make test`. | PASS |

**Проверенные аналогичные места:**
- Все 7 объявлений `x-no-edge-whitespace` в `server/openapi.json` (`PUT/DELETE /tags/subscription`, `PUT/DELETE /tags/blacklist`, `POST /articles` `tags`, `GET /articles` `include_tags`/`exclude_tags`) — все инлайновые и покрываются `check_endpoint_structure`.
- Все остальные проверки элементов списка в `tests/helpers.py` (`wrong_pointer`, `too_long_pointer`, `item_not_blank`, `item_pattern`, `item_min`) переведены на `/<name>/0` или `/<name>/1`.
- `src/api/validation.py::parse_query` (фильтр `duplicate_names`) затрагивает только скалярные параметры, конфликт со списками отсутствует.
- Проверки уровня всего списка (`max_items`, дубликаты тегов, NUL/суррогаты через `_StrictInputModel._validate_input_invariants`) по-прежнему возвращают `/<name>` без индекса в соответствии с ADR 0031.
