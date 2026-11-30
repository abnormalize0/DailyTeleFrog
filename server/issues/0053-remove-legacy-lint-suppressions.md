---
id: 0053
title: Убрать legacy-подавления # noqa и # type: ignore (8 директив)
areas: [api, tests, quality]
date: 2026-11-30
---

# 0053. Убрать legacy-подавления `# noqa` и `# type: ignore` (`8` директив)

## Задача
Устранить все `8` существующих директив подавления линтера и тайпчекера, чтобы счётчик подавлений по всему проекту стал равен `0`.

## Что известно
По `quality/quality_baseline.json` в проекте зафиксировано `8` подавлений в `3` файлах:
1. `src/api/api.py` (`1`× `# noqa: F401`) — side-effect импорт `routes` для регистрации `@app.route`. Можно заменить на явную функцию регистрации или использование экспортируемого объекта.
2. `src/api/tests/test_api_info.py` (`1`× `# noqa: F401`) — side-effect импорт `src.api.api`.
3. `src/tests/test_request_status.py` (`6`× `# type: ignore[arg-type]`) — намеренная передача невалидных типов в негативных unit-тестах `Status`. Можно вынести невалидные значения через `object` / явную проверку без подавления `mypy` (правка существующего теста требует согласования для `quality/guard.py`).

## Готово, когда
- Секция `suppressions` в `quality/quality_baseline.json` полностью пуста (`0` директив подавления во всём `server/`).
- Обновлены `quality/quality_baseline.json` и `QUALITY_DEBT.md`, `make verify` и полный `make test` проходят.
