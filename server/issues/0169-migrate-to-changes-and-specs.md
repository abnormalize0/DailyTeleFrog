---
id: 0169
title: Зафиксировать ADR 0032 и выполнить переезд с issues/ на changes/ и specs/
areas: [architecture, process, docs]
date: 2026-12-23
priority: P1
spec_required: false
recommended_model: pro
---

# 0169. Зафиксировать ADR 0032 и выполнить переезд с `issues/` на `changes/` и `specs/`

## Цель

Утвердить новый spec-driven процесс разработки в `decisions/0032-spec-driven-workflow.md` и выполнить структурный переезд репозитория:
1. Единственным реестром открытых задач становится `server/changes/` (`1 папка = 1 задача`); закрытые папки удаляются в рабочем дереве после переноса изменений в `server/specs/` и `decisions/`.
2. Создаётся каркас `server/specs/` и шаблоны для канонического описания текущего поведения бэкенда.
3. Журналы качества (`audits/`, `REJECT_LOG.md`) выносятся из каталога задач.
4. Актуализируются пути и структурные правила в `AGENTS.md` и скиллах (включая ветки `change-*`, многострочное сообщение коммита с таблицей AC и шаг синка `specs/`).

## Контекст и проблема

Сейчас задачи живут в `server/issues/`, а закрытые тикеты накапливаются в `server/issues/done/`. Из-за этого переезд тикетов ломает файловые ссылки из ADR (например, ссылка на `0141` в `decisions/0031`), сотни архивных файлов засоряют `grep` агентов, а у бэкенда нет отдельного источника правды о текущем поведении продукта. Кроме того, формат одного `.md`-файла неудобен для фиксации хеша утверждённой спеки (`approved.sha256`) отдельно от рабочего чеклиста `tasks.md`.

## Инварианты

- В репозитории ровно три непересекающиеся сущности знаний:
  - `server/specs/{domain}.md` — **ЧТО** система делает сейчас (живая истина бэкенда);
  - `decisions/NNNN-*.md` (в корне репозитория, симлинк `server/decisions -> ../decisions`) — **ПОЧЕМУ** приняты долгосрочные решения и какие риски приняты (`0019`);
  - `server/changes/NNNN-slug/` — временная папка активной задачи (удаляется в рабочем дереве перед коммитом пользователя).
- Контрактом с клиентом остаётся `server/openapi.json`; `server/specs/` описывает только бэкенд.
- Коммиты, PR и мержи по-прежнему делает **только пользователь**. Вместо `issues/done/` доказательства выполнения задачи (что сделано, причины и таблица доказательств AC) сохраняются в теле финального коммита, которое агент выдаёт в п. 8 финального отчёта.
- В `decisions/` запрещены файловые ссылки на `issues/` или `changes/` — используются только текстовые ссылки по номеру (`#0141`).
- Ни одна открытая задача и ни один отчёт аудита не теряются при переезде.

## Область изменений

- `decisions/0032-spec-driven-workflow.md` (новый ADR).
- `server/specs/README.md` и `server/specs/_templates/{proposal,spec,design,tasks}.md` (новые файлы).
- `server/changes/README.md`, `server/changes/ROADMAP.md` и папки открытых задач `server/changes/NNNN-slug/proposal.md` (перенос всех открытых файлов из `server/issues/*.md`).
- Перенос `server/issues/audits/` → `server/docs/audits/` (сохранить все отчёты, поправить относительные ссылки внутри них).
- Перенос `server/issues/REJECT_LOG.md` → `server/quality/REJECT_LOG.md`.
- Удаление `server/issues/` целиком (включая `server/issues/done/` — история остаётся в Git).
- Обновление путей и структурных правил в:
  - `server/AGENTS.md` (префикс веток `change-<номер>-<короткое-имя>`, удаление папки задачи в п. 10, многострочное сообщение коммита с таблицей доказательств AC в п. 8 финального отчёта, актуальные пути к `changes/`, `specs/`, `quality/REJECT_LOG.md`);
  - `server/.agents/skills/dailytelefrog-backend/SKILL.md` (ветки `change-*`, пути `changes/`, новый порядок закрытия задачи без `issues/done/`);
  - `server/.agents/skills/dailytelefrog-decisions/SKILL.md` (убрать ссылки на `issues/`, закрепить запрет файловых ссылок из ADR на задачи);
  - `server/.agents/skills/dailytelefrog-new-api-method/SKILL.md` (расширить раздел «Пять мест и один порядок» до «Шесть мест и один порядок» за счёт обновления `server/specs/{domain}.md` и привязки тестов к `REQ-ID`);
  - `server/.agents/skills/dailytelefrog-self-review/SKILL.md`, `server/.agents/prompts/*.md`, `server/docs/*.md`, `server/quality/*` (только обновление путей, чтобы не осталось битых ссылок; содержательная переработка скиллов и аудита — в `0172` и `0173`);
  - `decisions/*.md` (замена файловых ссылок на `issues/` текстовыми `#NNNN`).

## Ограничения

- Правка `AGENTS.md`, `.agents/**`, `quality/*` требует согласования `ALLOW_PROTECTED_PATHS`.
- Код `src/` и `tests/` в этой задаче не изменяется.
- Не ломать симлинк `server/decisions -> ../decisions` и не перемещать корневую папку `decisions/`.

## Критерии приёмки

- [ ] AC-01. Создан `decisions/0032-spec-driven-workflow.md` (`status: accepted`, `scope: [backend]`), фиксирующий: разделение `specs/` / `decisions/` / `OpenAPI` / `changes/`, отказ от `issues/done/` с удалением папки задачи и сохранением таблицы доказательств AC в теле коммита пользователя, префикс веток `change-<номер>-<короткое-имя>`, правило триажа `spec_required: true | false` и отброшенные альтернативы (полный 13-шаговый state-machine harness с БД и OS-песочницами).
- [ ] AC-02. Созданы `server/specs/README.md` (префиксы `REQ-ID`: `SYS`, `AUTH`, `USR`, `ART`, `CMT`; формат `GIVEN / WHEN / THEN` и табличных `Scenario Outline`; правила Direct Patch и вертикальной нарезки эпиков) и шаблоны в `server/specs/_templates/{proposal,spec,design,tasks}.md`.
- [ ] AC-03. Все открытые задачи из `server/issues/` перенесены в `server/changes/NNNN-slug/proposal.md` (плюс добавлены `0170`–`0173`), а `server/changes/ROADMAP.md` содержит валидные относительные ссылки на все открытые папки.
- [ ] AC-04. `server/issues/audits/` перенесён в `server/docs/audits/`, `server/issues/REJECT_LOG.md` — в `server/quality/REJECT_LOG.md`, каталог `server/issues/` полностью удалён.
- [ ] AC-05. Обновлены `AGENTS.md`, `dailytelefrog-backend/SKILL.md`, `dailytelefrog-decisions/SKILL.md`, `dailytelefrog-new-api-method/SKILL.md` и остальные ссылки; проверка относительных markdown-ссылок по `server/` и корневому `decisions/` (с учётом симлинка `server/decisions`) даёт `0` битых ссылок, а `grep` по активным инструкциям и `quality/` не находит рабочих путей на `issues/`.

## Проверочные сценарии

- AC-03 / AC-04. Сверить список открытых задач до и после переезда — ни один открытый номер не потерян, все файлы отчётов аудита на месте в `server/docs/audits/`.
- AC-05. Прогнать проверку всех относительных markdown-ссылок в `server/` и `decisions/` (`0` ошибок) и выполнить `grep -rn "issues/" server/AGENTS.md server/.agents/ server/docs/ server/quality/ decisions/` (допустимо только историческое упоминание переезда в `decisions/0032` и архивных отчётах `v1`).
- Общая целостность: `make verify` проходит без ошибок.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`). Убедиться, что `server/issues/` удалён, а `0170`–`0173` добавлены в `server/changes/` и `server/changes/ROADMAP.md`. В финальном отчёте выдать готовое многострочное сообщение коммита с таблицей доказательств AC-01..AC-05.