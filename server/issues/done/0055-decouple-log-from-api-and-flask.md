---
id: 0055
title: Отвязать src/log.py от слоя src/api/ и Flask
areas: [api, logging, quality]
date: 2026-11-30
---

# 0055. Отвязать `src/log.py` от слоя `src/api/` и `Flask`

## Задача
Убрать обратную зависимость нижнего инфраструктурного модуля `src/log.py` от `src/api/errors.py` и `Flask`, перенеся HTTP-декоратор `@log.safe_api` (или его HTTP-обвязку) в слой `src/api/`.

## Что известно
- Сейчас `src/log.py` импортирует `flask` (`Response`, `make_response`, `request`) и `src.api.errors.problem_response`, из-за чего в `pyproject.toml` (`[tool.importlinter]`) модуль `src.log` не включён в независимые базовые модули наряду с `src.config` и `src.request_status`.
- В рамках задачи [0040](0040-logging-decorators-and-stdout-stream.md) запланирована перестановка `@log.safe_api` и доработка логирования — удобно согласовать или выполнить эти изменения совместно.

## Готово, когда
- `src/log.py` не импортирует `flask`, `werkzeug` и `src.api.*`.
- В `pyproject.toml` (`[tool.importlinter]`) `src.log` добавлен в контракт независимых базовых модулей (`source_modules`).
- Все контракты `import-linter`, `make verify` и полный `make test` проходят.

## Итог

- **Ветка:** `issue-0055-decouple-log-from-api-and-flask`
- **Что сделано:**
  - HTTP-декораторы `log_request`, `safe_api` и хелперы маскирования секретов (`_redact_body`, `_redact_headers`) вынесены из `src/log.py` в новый модуль `src/api/decorators.py`; в `src/log.py` оставлен только независимый декоратор `timer`.
  - Обновлены все 18 файлов маршрутов `src/api/routes/*.py` (переведены на `from ..decorators import log_request, safe_api`) и комментарий в `src/api/errors.py`.
  - Unit-тесты разделены: HTTP-тесты перенесены в `src/api/tests/test_decorators.py`, в `src/tests/test_log.py` оставлены тесты `timer` и добавлена AST-проверка отсутствия импортов `flask`, `werkzeug` и `src.api` (включая `from . import api`).
  - В `pyproject.toml` добавлен отдельный контракт `import-linter` для `src.log` (независимость от `src.db`, `src.backend`, `src.api`, `flask`, `werkzeug`, `sqlalchemy`) с сохранением запрета `src.log` в контракте `src.config`/`src.request_status`, а также `"src/api/decorators.py" = ["BLE001"]` в `per-file-ignores`; обновлены `quality/quality_baseline.json` (`ruff`: `1` → `0`) и `QUALITY_DEBT.md`.
  - Синхронизированы `decisions/0004-rest-api.md`, `decisions/0020-contract-first-openapi.md`, скиллы `dailytelefrog-backend` и `dailytelefrog-new-api-method`, а также ссылки в `issues/0040`, `issues/0007` и `issues/ROADMAP.md`.
  - По итогам независимого ревью (`REJECT`) добавлена запись в `REJECT_LOG.md` и устранены все обоснованные замечания.
- **Причины и решения:**
  - `BLE001` для `src/api/decorators.py` перенесён в `per-file-ignores` (вместо переноса в `quality/quality_baseline.json`), так как `quality/guard_git.py` запрещает добавлять новый ключ файла в baseline (zero-growth), а данная конфигурация была предварительно согласована с пользователем. При появлении новых функций в `src/api/decorators.py` стоит либо вынести `safe_api` в отдельный файл, либо не допускать там широких `except Exception`.
  - Порядок декораторов на маршрутах и отказ от `functools.wraps` не менялись — это предмет отдельной задачи `0040`.
