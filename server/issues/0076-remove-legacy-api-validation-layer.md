---
id: 0076
title: Удалить legacy-слой валидации (legacy_schema.py и обёртки shared/api_info)
areas: [api, tests]
date: 2026-12-02
---

# 0076. Удалить legacy-слой валидации (`legacy_schema.py` и обёртки `shared`/`api_info`)

## Проблема
После завершения `0056` в `src/api/` остался legacy-слой, который больше не используется ни одним боевым роутом и поддерживается только ради старых unit-тестов `src/api/tests/test_shared.py`:
- весь модуль `src/api/legacy_schema.py` (`model_from_pattern`);
- legacy-обёртки `check_structure`, `read_body`, `read_query`, `fill_default`, `_check_limits`, `_stored_size`, `_parse_query_value` в `src/api/shared.py:102-157`;
- `type_defaults` (`src/api/api_info.py:20-26`) и 8 ручных проекций `articles_post`..`auth_login_post` (`src/api/api_info.py:82-93`);
- устаревшие комментарии `api_info.TEXT_MAX_BYTES` / `api_info.ARTICLE_BODY_MAX_BYTES` в `src/db/scheme/{article,comment,user}.py` (константы переехали в `src/api/schemas/base.py`).

## Что нужно сделать
1. Перевести тесты из `src/api/tests/test_shared.py` на актуальный интерфейс `src/api/validation.py` / `src/api/schemas/` (согласовав `ALLOW_TEST_CHANGES_PATHS`).
2. Удалить `src/api/legacy_schema.py`, legacy-обёртки из `src/api/shared.py` и `type_defaults`/ручные проекции из `src/api/api_info.py` (сохранив `register_options_routes`).
3. Обновить устаревшие комментарии в `src/db/scheme/{article,comment,user}.py`.

## Готово, когда
- В `src/api/` отсутствует `legacy_schema.py` и неиспользуемые роутами legacy-обёртки в `shared.py`/`api_info.py`.
- Все unit- и e2e-тесты переведены на актуальный слой валидации, `make verify` и `make test` проходят без ошибок.
