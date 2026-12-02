---
id: 0079
title: Синхронизировать ADR, скиллы, документацию и докстринги после Этапа 3 и 0056
areas: [docs]
date: 2026-12-02
---

# 0079. Синхронизировать ADR, скиллы, документацию и докстринги после Этапа 3 и `0056`

## Проблема
Аудит документации выявил рассинхронизацию ADR, скиллов, `README.md` / `docs/dev-commands.md` и докстрингов с текущим кодом после Этапов 1–3, `0056` и `0021`:
1. **ADR (`decisions/`):**
   - `decisions/0004-rest-api.md:64,86,103` — добавить `> [!NOTE]` про `0020-contract-first-openapi.md` и убрать ссылки на ручной `api_info.py` / `read_body(api_info.articles_post)`.
   - `decisions/0007-input-rules.md:8,18,38` — заменить ссылки на `api_info.py`, `_USERNAME_RULES`..`_NEW_PASSWORD_RULES` и `shared._INVISIBLE_CHARS` на `src/api/schemas/base.py`, `src/api/text_rules.py`, `src/api/validation.py`.
   - `decisions/0011-validation-422-and-pointer-detail.md:8,23,47-48` — обновить ссылки с `api_info.py` / `shared.read_body` / `shared.check_structure` на `schemas/` (`field_meta(allowed=...)`) и `validation.py`.
   - `decisions/0012-account-security.md:8,23,32-33,38` — обновить `files` и текст с `api_info.py` на `src/api/schemas/{users,auth}.py`, исправить битые относительные ссылки `../issues/...` на `../server/issues/...`.
   - `decisions/0002-db-write-pattern-and-indexes.md:43` — обновить упоминание `_rating_expression()` (`article.py::pages_get` → `src/db/article_feed.py`).
   - `decisions/0019-accepted-risks-and-open-backlog.md:36` — в п. 11 уточнить, что `(0013)` относится к тикету `issues/done/0013-comment-tree-iterative.md`, а не к ADR `0013`.
   - `decisions/0021-unified-subscription-blacklist-tables.md:19,22,32` — уточнить область фразы «без `X-lock` на таблице `users`» с учётом `rows.lock_user_and_targets` и обновить ссылку на `done/0009-subscription-blacklist-race.md`.
2. **Скиллы (`.agents/skills/*/SKILL.md`):**
   - `dailytelefrog-db-schema/SKILL.md:72,90` — убрать примеры удалённых таблиц `user_blacklist`/`tag_blacklist` и заменить `api_info.py` на `src/api/schemas/`, `src/api/registry.py`, `make openapi`.
   - `dailytelefrog-backend/SKILL.md:87` — заменить пример комментария про `api_info.py` на `registry.py` / `routes/`.
   - `dailytelefrog-decisions/SKILL.md:54` — исправить ссылку на несуществующий `0001-api-half-rest.md`.
   - `dailytelefrog-new-api-method/SKILL.md:29-36` — согласовать заголовок «Четыре места и один порядок» с фактическим списком из 5 пунктов.
3. **Докстринги и README/docs:**
   - `src/api/routes/comments_like.py:47-54,78-85` — привести докстринги к единому формату роутов (`Принимает:` / `Отдает:` / `Ошибки:` / `Контракт:`).
   - `src/backend.py:180,344` (`delete_user`, `change_password`) — исправить `NotFound` в `Returns:` на фактический `Forbidden` (как в `change_email`).
   - `server/README.md:10,63` и `server/docs/dev-commands.md:6,25` — унифицировать упоминание `venv` / `.venv`.

## Что нужно сделать
Обновить все перечисленные документы, ADR, скиллы (с согласованием `ALLOW_PROTECTED_PATHS` для `.agents/**`) и докстринги.

## Готово, когда
- Все перечисленные ADR, скиллы, доки и докстринги соответствуют актуальной кодовой базе и не содержат битых ссылок.
- `make verify` проходит без ошибок.


## Итог: WontFix — массовая ревизия всех ADR/доков не требуется; затронутые доки обновляются точечно в задачах
