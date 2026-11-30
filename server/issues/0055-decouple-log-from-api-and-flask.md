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
