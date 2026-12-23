---
id: 0168
title: Актуализировать типы колонок и расположение create_all в скилле dailytelefrog-db-schema
areas: [docs, db, skills]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-022]
---

# 0168. Актуализировать типы колонок и расположение `create_all` в скилле `dailytelefrog-db-schema`

## Цель

Убрать устаревшие и вводящие в заблуждение примеры типов колонок (`Text`) и расположения `create_all` из `.agents/skills/dailytelefrog-db-schema/SKILL.md` перед проектированием новых таблиц (`0005` черновики, `0003` сообщества).

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-022`.

`.agents/skills/dailytelefrog-db-schema/SKILL.md:14, 39`:
1. Строка `39` утверждает: *«`Text` используется для длинного текста без явного предела: тексты статей, описания, комментарии»*. В реальной схеме ни один из трёх примеров не использует `Text`: `Article.body` — `MEDIUMTEXT` (до `16 777 215` Б, `ARTICLE_BODY_MAX_BYTES`), `User.description` — `String(256)`, `Comment.text` — `String(512)`. Единственная `Text`-колонка — `ArticlePreview.preview_content`, и у неё есть жёсткий предел MySQL `65 535` байт (`TEXT_MAX_BYTES`), проверяемый на границе API.
2. Строка `14` ссылается на `scheme.Base.metadata.create_all в fixture server в tests/conftest.py`, хотя фактически `create_all` вынесен в `src/tests/db_guard.py::reset_test_schema` (вызывается из `src/conftest.py` и `tests/conftest.py`), а рабочая схема инициализируется через `src/db/init_db.py::init_db_schema` (`make init-db`).

## Инварианты

Примеры типов колонок, их лимитов в MySQL/API и точек создания схемы в `.agents/skills/dailytelefrog-db-schema/SKILL.md` точно соответствуют `src/db/scheme/*.py`, `src/api/schemas/base.py`, `src/db/init_db.py`, `src/tests/db_guard.py` и `dailytelefrog-new-api-method/SKILL.md`.

## Первопричина

При переводе `Article.body` на `MEDIUMTEXT`, сужении `User.description`/`Comment.text` и выносе `init_db.py`/`db_guard.py` разделы 1 и 4 скилла не обновлялись (в [0142](0142-align-index-skill.md) правили только раздел 8 про индексы).

## Область изменений

- `.agents/skills/dailytelefrog-db-schema/SKILL.md` (разделы 1 и 4).
- Сверка с `src/db/scheme/*.py`, `src/api/schemas/base.py`, `src/db/init_db.py`, `src/tests/db_guard.py` и `.agents/skills/dailytelefrog-new-api-method/SKILL.md:70`.

## Ограничения

- Правка `.agents/skills/dailytelefrog-db-schema/SKILL.md` требует явного согласования `ALLOW_PROTECTED_PATHS`.
- Изменять только документацию скилла; схему БД, код и тесты не трогать.

## Критерии приёмки

- [x] AC-01 (AUD-20261221-0456784-022, уточнено под ADR 0032 по согласованию с пользователем). В разделе 4 `dailytelefrog-db-schema/SKILL.md` явно разведены `String(n)` (в т.ч. `User.description = String(1024)`, `Comment.text = String(2048)`, `Article.title = String(256)`, `User.avatar = String(2048)`), `Text` (до `65 535` байт, `Article.article_preview` со структурными лимитами `ARTICLE_PREVIEW_TEXT_MAX_LENGTH` / `ARTICLE_PREVIEW_IMAGE_MAX_LENGTH`) и `MEDIUMTEXT` (до `16 777 215` байт, `Article.body` со структурными лимитами `ARTICLE_BODY_MAX_BLOCKS` × `ARTICLE_BLOCK_CONTENT_MAX_LENGTH`) с указанием обязательного ограничения размера на границе API (структурные лимиты или явный байтовый лимит с `x-max-bytes`); смежные упоминания удалённой таблицы `article_preview`, блоков редактора и удалённых констант `TEXT_MAX_BYTES`/`ARTICLE_BODY_MAX_BYTES` синхронизированы в `dailytelefrog-db-schema/SKILL.md` (разделы 2, 9, 10) и `dailytelefrog-new-api-method/SKILL.md` (раздел 6).
- [x] AC-02 (AUD-20261221-0456784-022). В разделе 1 указаны актуальные точки создания схемы (`src/db/init_db.py::init_db_schema` для `make init-db` / `make run` и `src/tests/db_guard.py::reset_test_schema` для unit/e2e фикстур).

## Проверочные сценарии

- AC-01. Сверить каждый пример в разделе 4 с `src/db/scheme/{article,comment,user}.py`, `src/api/schemas/base.py`, `src/api/shared.py` и `decisions/0032-content-limits-blocks-and-server-preview.md`.
- AC-02. Сверить упоминания `create_all`, `init_db_schema` и `reset_test_schema` с `src/db/init_db.py`, `src/tests/db_guard.py`, `src/conftest.py`, `tests/conftest.py`; выполнить `make verify` (с `ALLOW_PROTECTED_PATHS`).

## Перед закрытием

Проверить ссылки и выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`).

## Итог

- **Ветка** — `issue-0168-align-db-schema-skill-column-types`.
- **Что сделано** — обновлены разделы 1, 2, 4, 9 и 10 в `.agents/skills/dailytelefrog-db-schema/SKILL.md` (актуальные точки создания схемы `src/db/init_db.py::init_db_schema` и `src/tests/db_guard.py::reset_test_schema`, фактический цикл пересоздания таблиц в unit/e2e-тестах, разведение `String(n)` / `Text` / `MEDIUMTEXT` с примерами из текущей схемы и правилом лимитов на границе API, удаление устаревших ссылок на таблицу `article_preview` и отложенное решение по блокам редактора) и раздел 6 в `.agents/skills/dailytelefrog-new-api-method/SKILL.md` (замена удалённых `TEXT_MAX_BYTES`/`ARTICLE_BODY_MAX_BYTES` на актуальное правило из ADR 0032 и `0025`).
- **Причины и решения** — после постановки `0168` (2026-12-21) был принят и реализован ADR `decisions/0032-content-limits-blocks-and-server-preview.md` (2026-12-22), изменивший `User.description` (`String(1024)`), `Comment.text` (`String(2048)`), удаливший таблицу `article_preview` (перенесена в `Article.article_preview: Text`) и байтовые константы `TEXT_MAX_BYTES`/`ARTICLE_BODY_MAX_BYTES` (заменены структурными лимитами). По прямому согласованию с пользователем уточнён `AC-01` и открыт гранулярный `ALLOW_PROTECTED_PATHS` для обоих файлов скиллов; код, схема БД и тесты не затрагивались. Независимое ревью (`dailytelefrog-self-review`) пропущено по `AGENTS.md` п. 9 как чисто документационная правка.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | Сверка `.agents/skills/dailytelefrog-db-schema/SKILL.md` (разделы 2, 4, 9, 10) и `.agents/skills/dailytelefrog-new-api-method/SKILL.md` (раздел 6) с `src/db/scheme/{article,comment,user,base}.py`, `src/api/schemas/base.py`, `src/api/shared.py` и `decisions/0032-content-limits-blocks-and-server-preview.md`: все типы (`String(n)`, `Text` 65 535 Б, `MEDIUMTEXT` 16 777 215 Б), примеры колонок (`User.description = String(1024)`, `Comment.text = String(2048)`, `Article.article_preview = Text`, `Article.body = MEDIUMTEXT`) и правило лимитов на границе API (структурные лимиты или `x-max-bytes`) точно совпадают с кодом. | PASS |
| AC-02 | Сверка раздела 1 `.agents/skills/dailytelefrog-db-schema/SKILL.md` с `src/db/init_db.py::init_db_schema`, `Makefile` (`init-db`/`run`), `src/tests/db_guard.py::reset_test_schema`, `src/conftest.py` и `tests/conftest.py`; `ALLOW_PROTECTED_PATHS=".agents/skills/dailytelefrog-db-schema/SKILL.md,.agents/skills/dailytelefrog-new-api-method/SKILL.md" make verify` — `GUARD PASSED`, `86 passed`, `QUALITY GATE PASSED`. | PASS |

**Проверенные аналогичные места** — поиск по `.agents/`, `docs/`, `AGENTS.md`, `ARCH_INVARIANTS.md` (`grep` по `TEXT_MAX_BYTES`, `ARTICLE_BODY_MAX_BYTES`, `ArticlePreview`, `preview_content`, `article_preview`, `create_all`, `String(256)`, `String(512)`, `MediumText`): в `docs/dev-commands.md:43,45` описание `db_guard.py` и `reset_test_schema` уже актуально; в `.agents/skills/dailytelefrog-new-api-method/SKILL.md:68` удалённые константы исправлены в рамках этой задачи; других расхождений в скиллах и документации не найдено.
