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

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-021`.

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

- [x] AC-01 (AUD-20261221-0456784-021). После `make test-env` команда `docker exec -w /app server-test python3 -m pytest tests --collect-only -q` завершается с кодом `0`, при этом `make test` и `make test-unit` сохраняют штатное поведение, а prod-образ `code_server:1.0` по-прежнему не содержит `tests/`.
- [x] AC-02 (AUD-20261221-0456784-021). В `docs/dev-commands.md:34-41` задокументировано обновление как `./src/.`, так и `./tests/.` в контейнере `server-test`.

## Проверочные сценарии

- AC-01. В изолированном тестовом окружении выполнить `make test-env` → `docker exec -w /app <TEST_SERVER_CONTAINER> python3 -m pytest tests --collect-only -q` (exit `0`) и проверить `make test`.
- AC-02. Проверить команды из `docs/dev-commands.md:34-41` и `make verify`.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`) и `make test`.

## Итог

- **Ветка** — `issue-0167-sync-test-env-and-dev-commands-e2e`.
- **Что сделано** — синхронизированы `Makefile` и `docs/dev-commands.md`:
  - в `Makefile` команда `docker cp ./tests $(TEST_SERVER_CONTAINER):/app/tests` перенесена из цели `test` в цель `test-env` (сразу после запуска `$(TEST_SERVER_CONTAINER)`) с комментарием о сохранении кэша образа `code_server:test` и готовности контейнера к выборочному запуску `pytest tests` после `make test-env` и `make test-unit`;
  - в `docs/dev-commands.md` уточнено предусловие блока выборочного запуска pytest (`make test-env`, `make test-unit` или `make test`) и добавлена команда `docker cp ./tests/. server-test:/app/tests/` рядом с обновлением `./src/.`.
- **Причины и решения** — ранее `./tests` копировались только внутри цели `make test`, из-за чего после `make test-env` или `make test-unit` контейнер `server-test` не содержал `/app/tests`. Копирование перенесено именно в `test-env` (а не в `COPY` внутри `deployment/code_server.dockerfile`), чтобы правки e2e-тестов не инвалидировали кэш сборки образа `code_server:test`, а prod-образ `code_server:1.0` не затрагивался. Независимое ревью (`dailytelefrog-self-review`) пропущено по критерию `AGENTS.md` п. 9 (мелкая локальная правка `<= 100` строк в 2 файлах без изменения схемы БД, Auth или API-контракта).

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `make test-env` (exit 0, скопировано 914kB в `server-test:/app/tests`) → `docker exec -w /app server-test python3 -m pytest tests --collect-only -q` (`157 tests collected in 0.81s`, exit 0); `make test-unit` (`900 passed`, exit 0) → `pytest tests --collect-only -q` (`157 tests collected in 0.74s`, exit 0); полный `make test` (`900 passed` unit + `157 passed` e2e, логи скопированы, exit 0); `make build-code && docker run --rm code_server:1.0 ls -la /app && docker run --rm code_server:1.0 sh -c 'test ! -e /app/tests'` (в `/app` только `openapi.json` и `src`, `/app/tests` отсутствует, exit 0). | PASS |
| AC-02 | В `docs/dev-commands.md:32-41` задокументированы `docker cp ./src/. server-test:/app/src/` и `docker cp ./tests/. server-test:/app/tests/`; проверено выполнение обеих команд на работающем `server-test` с проверкой `test ! -e /app/tests/tests` и выборочным e2e-тестом `pytest tests -v -k test_auth_login_post` (`1 passed, 156 deselected`, exit 0); `ALLOW_PROTECTED_PATHS="Makefile" make verify` (`GUARD PASSED`, `87 passed`, `QUALITY GATE PASSED`). | PASS |

**Проверенные аналогичные места** — проверены `README.md`, `.agents/skills/dailytelefrog-backend/SKILL.md`, `deployment/code_server.dockerfile`, `deployment/scoped_env.py` и `decisions/` по упоминаниям `test-env`, `server-test` и `docker cp`:
- `README.md` описывает только цели `make test` и `make test-unit` без команд выборочного `docker exec` — правки не требуются;
- `.agents/skills/dailytelefrog-backend/SKILL.md:101` приводит `docker exec -w /app -t server-test python3 -m pytest <src|tests> -v -k <имя_теста>` — теперь работает после `make test-env`/`make test-unit` без изменения скилла;
- `deployment/code_server.dockerfile` не менялся (`prod`-образ по-прежнему содержит только `src/` без unit-тестов и `openapi.json`).
