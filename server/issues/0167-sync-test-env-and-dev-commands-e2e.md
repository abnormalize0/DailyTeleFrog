---
id: 0167
title: Синхронизировать make test-env и docs/dev-commands.md для выборочного запуска e2e-тестов
areas: [infra, docs, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-021]
---

# 0167. Синхронизировать `make test-env` и `docs/dev-commands.md` для выборочного запуска e2e-тестов

## Цель

Сделать так, чтобы все документированные команды выборочного запуска `pytest tests` и обновления кода в `server-test` из `docs/dev-commands.md:34-41` (и `dailytelefrog-backend/SKILL.md:100`) гарантированно работали сразу после `make test-env` и `make test-unit`.

## Проблема

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-021`.

`deployment/code_server.dockerfile:42-52`, `Makefile:95-134`, `docs/dev-commands.md:34-41`, `.agents/skills/dailytelefrog-backend/SKILL.md:100`.
Stage `test` в `code_server.dockerfile` и цель `make test-env` не копируют `./tests` в контейнер `server-test` — `docker cp ./tests $(TEST_SERVER_CONTAINER):/app/tests` выполняется только внутри `make test` (`Makefile:131`). Из-за этого:
1. После `make test-env` или `make test-unit` 4 из 5 документированных команд `pytest tests ...` в `docs/dev-commands.md:36-39` падают с `ERROR: file or directory not found: tests`.
2. В `docs/dev-commands.md:40` указано только `docker cp ./src/. server-test:/app/src/` без команды обновления `./tests/.`.

## Инварианты

После `make test-env` контейнер `server-test` готов к запуску как unit-тестов (`pytest src`), так и выборочных e2e-тестов (`pytest tests`), а шпаргалка `docs/dev-commands.md` описывает обновление обеих директорий (`./src/.` и `./tests/.`).

## Первопричина

Копирование `./tests` исторически оставили в цели `make test` вместо `make test-env`, а в `docs/dev-commands.md` задокументировали обновление только `./src/.`.

## Область изменений

- `Makefile` (перенос `docker cp ./tests $(TEST_SERVER_CONTAINER):/app/tests` в `test-env` без дублирования или с актуальным обновлением в `test`).
- `docs/dev-commands.md:34-41` (добавить `docker cp ./tests/. server-test:/app/tests/`).
- Проверить согласованность с `README.md` и `.agents/skills/dailytelefrog-backend/SKILL.md:100`.

## Ограничения

- Правка `Makefile` требует явного согласования `ALLOW_PROTECTED_PATHS`.
- Не включать `tests/` в prod-образ `code_server:1.0` (`--target prod`).

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-021). После `make test-env` команда `docker exec -w /app server-test python3 -m pytest tests --collect-only -q` завершается с кодом `0`, при этом `make test` и `make test-unit` сохраняют штатное поведение, а prod-образ `code_server:1.0` по-прежнему не содержит `tests/`.
- [ ] AC-02 (AUD-20261221-0456784-021). В `docs/dev-commands.md:34-41` задокументировано обновление как `./src/.`, так и `./tests/.` в контейнере `server-test`.

## Проверочные сценарии

- AC-01. В изолированном тестовом окружении выполнить `make test-env` → `docker exec -w /app <TEST_SERVER_CONTAINER> python3 -m pytest tests --collect-only -q` (exit `0`) и проверить `make test`.
- AC-02. Проверить команды из `docs/dev-commands.md:34-41` и `make verify`.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`) и `make test`.
