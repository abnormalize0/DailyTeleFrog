---
id: 0098
title: Синхронизировать ADR (0004, 0007, 0011, 0023-0025, 0029), корневые .md и скиллы
areas: [docs, skills, process]
date: 2026-12-11
---

# 0098. Синхронизировать ADR (`0004`, `0007`, `0011`, `0023`–`0025`, `0029`), корневые `.md` и скиллы

## Задача
Устранить выявленные аудитом прямые противоречия между действующими ADR, правилами агента (`ARCH_INVARIANTS.md`, `AGENTS.md`), скиллами (`.agents/skills/`) и документацией (`README.md`, `docs/dev-commands.md`, `issues/0005-article-drafts.md`, устаревшие комментарии в `src/`).

## Что известно
- **Активные ссылки на `superseded` ADR `0020` (заменён на `0025`):** `ARCH_INVARIANTS.md:12`, `README.md:82`, `decisions/0003-token-based-auth.md:15`, `decisions/0004-rest-api.md:20,89`, `decisions/0007-input-rules.md:18,43`, `decisions/0011-validation-422-and-pointer-detail.md:17,23`, `decisions/0029-comment-resource-get-contract.md:37`.
- **Противоречия в `## Правило для агента` действующих ADR:**
  - `decisions/0011`: ссылается на удалённые `field_meta(allowed=[...])`, `_validate_single_field` и автогенерацию `OPTIONS` (конфликт с `0025`).
  - `decisions/0004`: требует регистрировать `OPTIONS` в `api.py`, содержит удалённый `server/src/api/api_info.py` в `files:`, устаревшие маршруты (`GET /articles?indexes=0`, `GET /comments/{id}?requested_data=...`) без ссылок на `0028`/`0029`, не содержит `503 ServiceUnavailable` (`0027`), и строка 88 упоминает `400`/`root`/подписки в теле.
  - `decisions/0007:60`: упоминает удалённый `OPTIONS /users` и неякорный regex `"[a-z0-9_-]+"` вместо `"^[a-z0-9_-]+$"`.
  - `decisions/0023`: ссылается на `Makefile::RUN_SERVER` (перенесено в `CMD` в `0027`) и `OPTIONS`-обработчики.
  - `decisions/0024` и `decisions/0025`: не отражают добавленное в `0085` правило `x-no-edge-whitespace` для тегов.
  - `decisions/0002` и `decisions/0008`: содержат устаревшие упоминания `pages_get`, «непокрытых колонок» и «нерешённого» RESTRICT, а также устаревшее объяснение `IS NULL` в `0008`.
- **Противоречия в скиллах и корневых правилах:**
  - `.agents/skills/dailytelefrog-new-api-method/SKILL.md:66-69`: предписывает удалённые ключи (`item_type`, `item_max_length`, `item_not_blank`, `pattern_reason`) и опускает `503 ServiceUnavailable`.
  - `.agents/skills/dailytelefrog-db-schema/SKILL.md:33,40,52,71`: требует `Optional[...]` (падает на `ruff UP007/UP045`), указывает ошибочный ключ `article_id + author_username` (в коде `username`) и удалённую модель `ArticleLike`.
  - `AGENTS.md:17` и `.agents/skills/dailytelefrog-backend/SKILL.md:23`: не упоминают, что `quality/guard.py` также защищает `conftest.py`.
  - `.agents/skills/dailytelefrog-decisions/SKILL.md:97-98` (шаблон примера от `0001`) и `dailytelefrog-self-review/SKILL.md:46` vs `68`.
- **Прочая документация и комментарии:** `docs/dev-commands.md:11` (уточнить `source .env` и `CORS_ORIGINS`), `issues/0005-article-drafts.md:15` (`pages_get` → `feed_get`), устаревшие комментарии `pages_get`/`OPTIONS`/`run_server`/`Python 3.10` в `src/db/scheme/article.py`, `article_tag.py`, `base.py`, `src/db/article.py`, `src/api/api.py`, `registry.py`, `wsgi.py`, `articles_item.py`, `tests/helpers.py`.
- Правка `AGENTS.md`, `ARCH_INVARIANTS.md` и `.agents/**` требует согласования `ALLOW_PROTECTED_PATHS`.

## Готово, когда
- Все ссылки на `superseded 0020` заменены на `0025`, а противоречия в `0002`, `0004`, `0007`, `0008`, `0011`, `0023`–`0025`, `0029` устранены (с сохранением истории решений по правилам `dailytelefrog-decisions`).
- Скиллы `.agents/skills/` и корневые `.md` (`AGENTS.md`, `ARCH_INVARIANTS.md`, `README.md`, `docs/dev-commands.md`) полностью соответствуют текущему коду и `pyproject.toml`.
- Устаревшие комментарии в `src/` и `issues/0005-article-drafts.md` синхронизированы.
- `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`) проходит.

## Итог
- **Ветка:** `issue-0098-sync-adrs-docs-and-skills-after-audit`
- **Что сделано:**
  - Заменены все активные ссылки на `superseded 0020` на `0025` (`ARCH_INVARIANTS.md`, `README.md`, `decisions/0003`, `0004`, `0007`, `0011`, `0029`).
  - Устранены противоречия в ADR `0002`, `0004`, `0007`, `0008`, `0011`, `0023`–`0025`, `0029` (убраны ссылки на удалённые `api_info.py`, `field_meta`, `_validate_single_field`, кастомные `OPTIONS`, `Makefile::RUN_SERVER`, устаревшее объяснение `IS NULL`, добавлены `503 ServiceUnavailable`, `x-no-edge-whitespace` и ссылки на `0005`/`0027`/`0028`/`0029`).
  - Синхронизированы `AGENTS.md`, `ARCH_INVARIANTS.md`, `README.md`, `docs/dev-commands.md`, `issues/0005-article-drafts.md` и 5 скиллов `.agents/skills/` (`dailytelefrog-backend`, `dailytelefrog-db-schema`, `dailytelefrog-decisions`, `dailytelefrog-new-api-method`, `dailytelefrog-self-review`).
  - Обновлены устаревшие комментарии в `src/db/scheme/{article,article_tag,base}.py`, `src/db/article.py`, `src/api/{api,registry,wsgi}.py`, `src/api/routes/articles_item.py` и `tests/helpers.py`.
- **Причины и решения:** документация, ADR и скиллы отстали от кода после серии рефакторингов `0082`–`0097` (переход на нативный Pydantic v2 и отказ от legacy `OPTIONS`, `feed_get`, единые таблицы реакций, `CMD` Gunicorn, `x-no-edge-whitespace`). Все правки ADR выполнены с сохранением истории решений по правилам `dailytelefrog-decisions`. Исполняемый код и контракты не менялись.
