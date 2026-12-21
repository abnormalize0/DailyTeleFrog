---
id: 0145
title: Унифицировать путь локального виртуального окружения
areas: [docs, infra]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-027]
---

# 0145. Унифицировать путь локального виртуального окружения

## Цель

Согласовать создание и активацию окружения в README, документации и `make setup-dev`.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-027.

`README.md:10–11` и `docs/dev-commands.md:6–7` используют `venv`, а `Makefile` создаёт `.venv`. `git check-ignore` подтвердил исключение только `.venv` из этих двух каталогов.

## Инварианты

Локальная инструкция и `make setup-dev` используют одно окружение, исключённое из Git.

## Первопричина

Путь в двух инструкциях отличается от пути, который создаёт Makefile и игнорирует Git.

## Область изменений

`README.md`, `docs/dev-commands.md`, цель `setup-dev` и выбор интерпретатора в `quality/verify.sh`.

## Ограничения

Изменить только документацию. Не переносить существующие окружения пользователя и не менять правила Git.

## Критерии приёмки

- [x] AC-01 (AUD-027). Создание и активация в обеих инструкциях ведут в `.venv` из `server/`.
- [x] AC-02 (AUD-027). Инструменты `make verify` используют ожидаемый интерпретатор, файлы окружения не перечисляются как новые файлы Git.

## Проверочные сценарии

- AC-01. В одноразовой копии пройти команды из обеих инструкций и сопоставить `sys.executable` с путём `make setup-dev`.
- AC-02. Проверить `git check-ignore .venv/bin/python`, `git status --short` и выбор Python при запуске проверок из `server/`.

## Перед закрытием

Проверить ссылки и выполнить `make verify`.

## Итог

- **Ветка** — `issue-0145-align-local-venv-docs`.
- **Что сделано** — в `README.md` и `docs/dev-commands.md` команды создания и активации локального виртуального окружения переведены с `venv` на `.venv` (`python3 -m venv .venv`, `source .venv/bin/activate`).
- **Причины и решения** — `Makefile` (`setup-dev`, `openapi`, `audit-prep`), `quality/verify.sh` и `server/.gitignore` (`.*`) уже используют `.venv`, тогда как две инструкции указывали `venv`. Правка ограничена документацией без переноса существующих окружений и изменения правил Git.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (AUD-027) | В одноразовом каталоге выполнены `python3 -m venv .venv && source .venv/bin/activate`: `sys.prefix == "<tmp>/.venv"`, `os.path.samefile(sys.executable, "<tmp>/.venv/bin/python")` — `True` (совпадает с `make setup-dev`). | PASS |
| AC-02 (AUD-027) | `git check-ignore -v .venv/bin/python` → `server/.gitignore:13:.* .venv/bin/python`; `git status --short` не содержит файлов `.venv`; `ls -la .venv/bin/python` указывает на `python3`; `make verify` прошёл (`GUARD PASSED`, `64 passed`, `QUALITY GATE PASSED`). | PASS |

**Проверенные аналогичные места** — `Makefile` (`setup-dev`, `openapi`, `audit-prep`) и `quality/verify.sh` уже используют `.venv`; `quality/quality_checks.py` исключает `.venv`; `deployment/os_server.dockerfile` и `decisions/0027` относятся к контейнерному `/opt/venv`; `AGENTS.md:60` упоминает `venv` как общий термин и относится к защищённым файлам (не изменялся).
