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

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-018`.

`Makefile:18,29,33,57-58,100`, `deployment/code_server.dockerfile:4,16,42`. `Makefile` объявляет `OS_IMAGE ?= os_server:1.0`, собирает `-t $(OS_IMAGE)` в `build-os` и проверяет `docker image inspect $(OS_IMAGE)` в `run`, но `build-code` и `test-env` не передают `--build-arg OS_IMAGE=$(OS_IMAGE)`, а в `code_server.dockerfile` во всех трёх stage (`prod-src`, `prod`, `test`) жёстко написано `FROM os_server:1.0`. В результате изолированная сборка с нестандартным `OS_IMAGE=...` либо падает без `os_server:1.0`, либо молча берёт старый `os_server:1.0`.

## Инварианты

Переопределение `OS_IMAGE=<custom>` в `make build-os`, `make build-code`, `make run`, `make test-env` и `make test` использует именно `<custom>` во всех stage сборки `code_server.dockerfile`, а значение по умолчанию остаётся `os_server:1.0`.

## Первопричина

В [0131](done/0131-restart-after-successful-build.md) (`33f379c`) параметризовали имя базового образа в `Makefile`, не добавив `ARG OS_IMAGE` в Dockerfile и `--build-arg` в команды `docker build`.

## Область изменений

- `deployment/code_server.dockerfile` (`ARG OS_IMAGE=os_server:1.0` до первого `FROM` и `FROM ${OS_IMAGE} AS ...` в `prod-src`, `prod`, `test`).
- `Makefile` (`--build-arg OS_IMAGE=$(OS_IMAGE)` в `build-code` и `test-env`).

## Ограничения

- Правка `Makefile` требует явного согласования `ALLOW_PROTECTED_PATHS`.
- Не менять состав слоёв, права `appuser`, `HEALTHCHECK` и поведение с дефолтным `OS_IMAGE=os_server:1.0`.

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-018). В `deployment/code_server.dockerfile` объявлен `ARG OS_IMAGE=os_server:1.0`, все stage используют `FROM ${OS_IMAGE}`, а `Makefile` передаёт `--build-arg OS_IMAGE=$(OS_IMAGE)` в `build-code` и `test-env`.
- [ ] AC-02 (AUD-20261221-0456784-018). Сборка с кастомным `OS_IMAGE` (например `docker tag os_server:1.0 os_server:audit-tmp && make build-code OS_IMAGE=os_server:audit-tmp SERVER_IMAGE=code_server:audit-tmp`) и `make -n test-env OS_IMAGE=os_server:audit-tmp` используют переданный тег.

## Проверочные сценарии

- AC-01. Проверить `make -n build-code OS_IMAGE=os_server:custom` и `make -n test-env OS_IMAGE=os_server:custom` на наличие `--build-arg OS_IMAGE=os_server:custom`.
- AC-02. Негативный сценарий: `make build-code OS_IMAGE=os_server:nonexistent-tag SERVER_IMAGE=code_server:tmp` должен упасть на `FROM os_server:nonexistent-tag` (а не молча собраться из `os_server:1.0`). Позитивный сценарий: сборка с существующим тегом `os_server:custom` проходит и `docker image inspect` подтверждает сборку.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`) и `make test`.
