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

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-022`.

`.agents/skills/dailytelefrog-db-schema/SKILL.md:14, 39`:
1. Строка `39` утверждает: *«`Text` используется для длинного текста без явного предела: тексты статей, описания, комментарии»*. В реальной схеме ни один из трёх примеров не использует `Text`: `Article.body` — `MEDIUMTEXT` (до `16 777 215` Б, `ARTICLE_BODY_MAX_BYTES`), `User.description` — `String(256)`, `Comment.text` — `String(512)`. Единственная `Text`-колонка — `ArticlePreview.preview_content`, и у неё есть жёсткий предел MySQL `65 535` байт (`TEXT_MAX_BYTES`), проверяемый на границе API.
2. Строка `14` ссылается на `scheme.Base.metadata.create_all в fixture server в tests/conftest.py`, хотя фактически `create_all` вынесен в `src/tests/db_guard.py::reset_test_schema` (вызывается из `src/conftest.py` и `tests/conftest.py`), а рабочая схема инициализируется через `src/db/init_db.py::init_db_schema` (`make init-db`).

## Инварианты

Примеры типов колонок, их лимитов в MySQL/API и точек создания схемы в `.agents/skills/dailytelefrog-db-schema/SKILL.md` точно соответствуют `src/db/scheme/*.py`, `src/api/schemas/base.py`, `src/db/init_db.py`, `src/tests/db_guard.py` и `dailytelefrog-new-api-method/SKILL.md`.

## Первопричина

При переводе `Article.body` на `MEDIUMTEXT`, сужении `User.description`/`Comment.text` и выносе `init_db.py`/`db_guard.py` разделы 1 и 4 скилла не обновлялись (в [0142](done/0142-align-index-skill.md) правили только раздел 8 про индексы).

## Область изменений

- `.agents/skills/dailytelefrog-db-schema/SKILL.md` (разделы 1 и 4).
- Сверка с `src/db/scheme/*.py`, `src/api/schemas/base.py`, `src/db/init_db.py`, `src/tests/db_guard.py` и `.agents/skills/dailytelefrog-new-api-method/SKILL.md:70`.

## Ограничения

- Правка `.agents/skills/dailytelefrog-db-schema/SKILL.md` требует явного согласования `ALLOW_PROTECTED_PATHS`.
- Изменять только документацию скилла; схему БД, код и тесты не трогать.

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-022). В разделе 4 `dailytelefrog-db-schema/SKILL.md` явно разведены `String(n)` (в т.ч. `User.description = String(256)`, `Comment.text = String(512)`), `Text` (до `65 535` байт, `ArticlePreview.preview_content`, `TEXT_MAX_BYTES`) и `MEDIUMTEXT` (до `16 777 215` байт, `Article.body`, `ARTICLE_BODY_MAX_BYTES`) с указанием обязательного лимита байт на границе API.
- [ ] AC-02 (AUD-20261221-0456784-022). В разделе 1 указаны актуальные точки создания схемы (`src/db/init_db.py::init_db_schema` для `make init-db` и `src/tests/db_guard.py::reset_test_schema` для unit/e2e фикстур).

## Проверочные сценарии

- AC-01. Сверить каждый пример в разделе 4 с `src/db/scheme/{article,article_preview,comment,user}.py` и `src/api/schemas/base.py`.
- AC-02. Сверить упоминания `create_all`, `init_db_schema` и `reset_test_schema` с `src/db/init_db.py`, `src/tests/db_guard.py`, `src/conftest.py`, `tests/conftest.py`; выполнить `make verify` (с `ALLOW_PROTECTED_PATHS`).

## Перед закрытием

Проверить ссылки и выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`).
