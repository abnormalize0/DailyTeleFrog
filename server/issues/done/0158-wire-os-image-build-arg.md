---
id: 0158
title: Прокинуть ARG OS_IMAGE в deployment/code_server.dockerfile и Makefile
areas: [deploy, infra]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-018]
---

# 0158. Прокинуть `ARG OS_IMAGE` в `deployment/code_server.dockerfile` и `Makefile`

## Цель

Обеспечить реальную работу переопределяемого параметра `OS_IMAGE` из `Makefile` во всех stage `deployment/code_server.dockerfile` для изолированных сборок и проверок.

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-018`.

`Makefile:18,29,33,57-58,100`, `deployment/code_server.dockerfile:4,16,42`. `Makefile` объявляет `OS_IMAGE ?= os_server:1.0`, собирает `-t $(OS_IMAGE)` в `build-os` и проверяет `docker image inspect $(OS_IMAGE)` в `run`, но `build-code` и `test-env` не передают `--build-arg OS_IMAGE=$(OS_IMAGE)`, а в `code_server.dockerfile` во всех трёх stage (`prod-src`, `prod`, `test`) жёстко написано `FROM os_server:1.0`. В результате изолированная сборка с нестандартным `OS_IMAGE=...` либо падает без `os_server:1.0`, либо молча берёт старый `os_server:1.0`.

## Инварианты

Переопределение `OS_IMAGE=<custom>` в `make build-os`, `make build-code`, `make run`, `make test-env` и `make test` использует именно `<custom>` во всех stage сборки `code_server.dockerfile`, а значение по умолчанию остаётся `os_server:1.0`.

## Первопричина

В [0131](0131-restart-after-successful-build.md) (`33f379c`) параметризовали имя базового образа в `Makefile`, не добавив `ARG OS_IMAGE` в Dockerfile и `--build-arg` в команды `docker build`.

## Область изменений

- `deployment/code_server.dockerfile` (`ARG OS_IMAGE=os_server:1.0` до первого `FROM` и `FROM ${OS_IMAGE} AS ...` в `prod-src`, `prod`, `test`).
- `Makefile` (`--build-arg OS_IMAGE=$(OS_IMAGE)` в `build-code` и `test-env`).

## Ограничения

- Правка `Makefile` требует явного согласования `ALLOW_PROTECTED_PATHS`.
- Не менять состав слоёв, права `appuser`, `HEALTHCHECK` и поведение с дефолтным `OS_IMAGE=os_server:1.0`.

## Критерии приёмки

- [x] AC-01 (AUD-20261221-0456784-018). В `deployment/code_server.dockerfile` объявлен `ARG OS_IMAGE=os_server:1.0`, все stage используют `FROM ${OS_IMAGE}`, а `Makefile` передаёт `--build-arg OS_IMAGE=$(OS_IMAGE)` в `build-code` и `test-env`.
- [x] AC-02 (AUD-20261221-0456784-018). Сборка с кастомным `OS_IMAGE` (например `docker tag os_server:1.0 os_server:audit-tmp && make build-code OS_IMAGE=os_server:audit-tmp SERVER_IMAGE=code_server:audit-tmp`) и `make -n test-env OS_IMAGE=os_server:audit-tmp` используют переданный тег.

## Проверочные сценарии

- AC-01. Проверить `make -n build-code OS_IMAGE=os_server:custom` и `make -n test-env OS_IMAGE=os_server:custom` на наличие `--build-arg OS_IMAGE=os_server:custom`.
- AC-02. Негативный сценарий: `make build-code OS_IMAGE=os_server:nonexistent-tag SERVER_IMAGE=code_server:tmp` должен упасть на `FROM os_server:nonexistent-tag` (а не молча собраться из `os_server:1.0`). Позитивный сценарий: сборка с существующим тегом `os_server:custom` проходит и `docker image inspect` подтверждает сборку.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`) и `make test`.

## Итог

- **Ветка** — `issue-0158-wire-os-image-build-arg`.
- **Что сделано** — по согласованию `ALLOW_PROTECTED_PATHS="Makefile"`:
  - в `deployment/code_server.dockerfile` объявлен глобальный `ARG OS_IMAGE=os_server:1.0` до первого `FROM`, а во всех трёх stage (`prod-src`, `prod`, `test`) жёсткий `FROM os_server:1.0` заменён на `FROM ${OS_IMAGE}`;
  - в `Makefile` добавлен `--build-arg OS_IMAGE=$(OS_IMAGE)` в команды `docker build` целей `build-code` и `test-env`;
  - в `docs/dev-commands.md` актуализировано описание `code_server.dockerfile` (`FROM ${OS_IMAGE}`, по умолчанию `os_server:1.0`).
- **Причины и решения** — ранее в `0131` ввели переменную `OS_IMAGE ?= os_server:1.0` в `Makefile`, но не пробросили её через `--build-arg` и глобальный `ARG` в multi-stage Dockerfile, из-за чего `build-code` и `test-env` всегда собирались из `os_server:1.0`. Объявление `ARG OS_IMAGE=os_server:1.0` до первого `FROM` делает аргумент доступным всем трём `FROM ${OS_IMAGE}` без изменения состава слоёв, прав `appuser`, `HEALTHCHECK` и поведения по умолчанию. Независимое ревью (`dailytelefrog-self-review`) пропущено по `AGENTS.md` п. 9 (мелкая локальная правка `<= 100` строк в 3 файлах без изменения схемы БД, Auth или API-контракта).

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (`AUD-20261221-0456784-018`) | `make -n build-code OS_IMAGE=os_server:custom` → `docker build --target prod --build-arg OS_IMAGE=os_server:custom -t code_server:1.0 -f deployment/code_server.dockerfile .`; `make -n test-env OS_IMAGE=os_server:custom` → `docker build --target test --build-arg OS_IMAGE=os_server:custom -t code_server:test -f deployment/code_server.dockerfile .`; значения по умолчанию (`make -n build-code`, `make -n test-env`) передают `--build-arg OS_IMAGE=os_server:1.0`. | PASS |
| AC-02 (`AUD-20261221-0456784-018`) | Негативные проверки: `make build-code OS_IMAGE=os_server:nonexistent-tag SERVER_IMAGE=code_server:tmp-0158` (exit `2`) и `docker build --target test --build-arg OS_IMAGE=os_server:nonexistent-tag ...` (exit `1`) падают на `Step 2 : FROM ${OS_IMAGE} AS prod-src` (`pull access denied for os_server`), не подменяя образ на `os_server:1.0`. Позитивные проверки: `docker tag os_server:1.0 os_server:audit-tmp && make build-code OS_IMAGE=os_server:audit-tmp SERVER_IMAGE=code_server:audit-tmp` — exit `0`, `user=appuser`, `HEALTHCHECK` сохранён; сборка поверх уникального базового образа `os_server:audit-0158` (`7c63f88e7781`, `LABEL dtf.os_image.test="custom-0158"`) для `prod` и `test` подтвердила наследование `prod_label=custom-0158` и `test_label=custom-0158` на всех трёх stage (`prod-src`, `prod`, `test`) и отсутствие `/app/src/conftest.py` и `/app/tests` в `prod` (временные образы удалены). `ALLOW_PROTECTED_PATHS="Makefile" make verify` (`GUARD PASSED`, `90 passed`, `QUALITY GATE PASSED`) и полный `make test` (`902 passed` unit + `159 passed` e2e). | PASS |

**Проверенные аналогичные места** — проверены все цели `Makefile` (`build-os` использует `-t $(OS_IMAGE)`, `run` проверяет `docker image inspect $(OS_IMAGE)` и прокидывает переопределения в рекурсивные `$(MAKE) build-os`/`$(MAKE) build-code`, `restart-server` вызывает `$(MAKE) build-code`, `build-db` использует независимый `deployment/code_mysql.dockerfile`, `test-unit`/`test` зависят от `test-env`), `deployment/os_server.dockerfile` и `deployment/code_mysql.dockerfile` (уже используют глобальные `ARG` до `FROM`), `docs/dev-commands.md` (обновлён) и `decisions/0027-reproducible-env-db-bootstrap-and-healthcheck.md` (описывает базовый стек по умолчанию, противоречий нет).
