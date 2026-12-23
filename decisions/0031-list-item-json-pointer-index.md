---
id: 0031
title: JSON Pointer с индексом элемента для плоских списков примитивов
status: accepted
implementation: done
scope: [backend, frontend]
areas: [api, tests]
files: [server/src/api/validation.py, server/tests/helpers.py, server/tests/test_helpers_contract.py, server/src/api/tests/test_shared.py, server/src/api/tests/test_tag_edge_whitespace.py, server/tests/routes/test_tag_edge_whitespace.py, server/tests/routes/test_articles.py]
date: 2026-12-21
updated: 2026-12-23
superseded_by:
supersedes:
---

# 0031. JSON Pointer с индексом элемента для плоских списков примитивов

Уточняет и обновляет правило формирования `pointer` для элементов плоских списков примитивов из [0025](0025-native-pydantic-and-drop-options-schema.md) и [0011](0011-validation-422-and-pointer-detail.md).

## Правило для агента
- Для ошибок валидации элемента плоского списка примитивов (`tags`, `include_tags`, `exclude_tags`, `include_authors`, `exclude_authors`, `requested_data` и т.п.) `src/api/validation.py::_format_loc_pointer` возвращает полный RFC 6901 JSON Pointer с индексом элемента (`/<имя>/<индекс>`, например `/tags/1`, `/include_tags/0`, `/requested_data/0`).
- Для ошибок уровня самого списка (`max_length`, неверный тип поля вместо списка, дубликаты тегов, NUL/NaN-инварианты уровня поля) `pointer` остаётся `/<имя>` (`/tags`, `/requested_data`).
- Тексты `detail` для ошибок элемента списка (`items must ...`, `must contain ...`) сохраняются без изменений.

## Контекст
При переходе на нативный Pydantic v2 ([0025](0025-native-pydantic-and-drop-options-schema.md)) для вложенных моделей использовался полный RFC 6901 JSON Pointer с индексом (`/blocks/1/text`), но для плоских списков примитивов (`len(loc) == 2 and isinstance(loc[0], str) and isinstance(loc[1], int)`) индекс намеренно отбрасывался (`/tags` вместо `/tags/1`) ради обратной совместимости со старыми тестами.

В задаче `server/issues/done/0141-verify-tag-whitespace-contract.md` (AUD-023) потребовалось проверять в контрактном хелпере указатель с индексом элемента для `x-no-edge-whitespace`. Сработало условие пересмотра из [0025](0025-native-pydantic-and-drop-options-schema.md), и пользователь принял решение перейти на единый формат RFC 6901 с индексом элемента.

## Решение
1. В `src/api/validation.py::_format_loc_pointer` убрано отбрасывание `loc[1]` для плоских списков: `pointer` всегда строится из всех сегментов `loc` (`"/" + "/".join(segments)`), при этом флаг `is_list_item` сохраняется для генерации `detail` (`items must ...` / `must contain ...`).
2. Контрактный e2e-хелпер `tests/helpers.py` обновлён на проверку `pointer` с индексом (`/<name>/0`, `/<name>/1`) для всех проверок элементов списка, включая добавленные проверки `x-no-edge-whitespace` (`no_edge_whitespace` / `item_no_edge_whitespace`).
3. Существующие unit- и e2e-тесты обновлены на новый формат `pointer`.

## Почему
- **Единый RFC 6901 для всех списков:** клиент получает одинаковый формат указателя и для вложенных структур (`/blocks/1/text`), и для плоских списков (`/tags/1`), без специального исключения.
- **Точная подсветка на клиенте:** при ошибке в одном теге из списка клиент сразу знает индекс проблемного элемента.

## Последствия
- **Бэкенд:** `_format_loc_pointer` стал проще и однороднее; `detail` не изменился.
- **Клиент (breaking change для обработки `errors[].pointer` плоских списков):** ошибки элементов `tags`, `include_tags`, `exclude_tags`, `include_authors`, `exclude_authors`, `requested_data` теперь приходят с `pointer` вида `"/<field>/<index>"` (например `"/tags/1"`, `"/requested_data/0"`), тогда как ошибки уровня всего списка (`must contain at most ...`, `must not contain duplicates`, `must be list`) по-прежнему приходят с `"/<field>"`.

## Что осталось сделать
- [x] Обновить `_format_loc_pointer` в `src/api/validation.py`.
- [x] Обновить `tests/helpers.py`, unit- и e2e-тесты.
- [x] Обновить примечания в [0025](0025-native-pydantic-and-drop-options-schema.md) и [0011](0011-validation-422-and-pointer-detail.md).
