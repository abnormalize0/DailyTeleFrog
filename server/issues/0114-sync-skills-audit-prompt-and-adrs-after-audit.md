---
id: 0114
title: Синхронизировать скиллы (db-schema, self-review), промпт аудита, ADR и README/dev-commands
areas: [docs, skills, process]
date: 2026-12-14
---

# 0114. Синхронизировать скиллы (`db-schema`, `self-review`), промпт аудита, ADR и `README`/`dev-commands`

## Задача
Устранить выявленные аудитом прямые противоречия с кодом и сломанные команды в обязательных скиллах агента, промпте архитектурного аудита, действующих ADR (`0009`, `0014`, `0023`, `0025`, `0027`) и локальных инструкциях (`README.md`, `docs/dev-commands.md`).

## Что известно
- **Противоречащие скиллы и промпт (защищены `guard.py` — потребуется `ALLOW_PROTECTED_PATHS`):**
  - `.agents/skills/dailytelefrog-db-schema/SKILL.md:58`: утверждает, что `comments.article_id`, `articles.author_username`, `articles.creation_date` получают `index=True`, а «внешний ключ, который не стоит первым в первичном ключе, всегда объявляется с `index=True`». В реальном коде (`src/db/scheme/comment.py`, `article.py`) эти три колонки покрыты составными индексами, а `src/db/tests/test_scheme.py:103, 115-116` явно запрещает одиночные индексы на них; правило также прямо противоречит `decisions/0002-db-write-pattern-and-indexes.md:20, 60-61` («если не покрыта уже существующим составным ключом»).
  - `.agents/skills/dailytelefrog-self-review/SKILL.md:21, 34, 61`: предписанная команда `git diff <base> -- server/ decisions/ ':!server/openapi.json' ':!server/issues/**' ':!issues/**'` при стандартном CWD = `server/` резолвит `server/` в несуществующий `server/server/` и `decisions/` в симлинк `server/decisions`, возвращая **пустой diff** (нужен `:(top)` или `git -C ..`); кроме того, `:21` говорит о «двух вызовах `git`», перечисляя три команды (`git merge-base`, `git status`, `git diff`).
  - `.agents/prompts/architectural-audit.md:33, 41`: строка `:33` называет «прямые запросы из routes в обход `backend.py`» нарушением границ слоёв, прямо противореча `.agents/skills/dailytelefrog-new-api-method/SKILL.md:17` и `pyproject.toml` (`import-linter` разрешает `src.api → src.db`, 13 маршрутов легитимно вызывают `src/db/*` напрямую; нарушением являются прямые SQLAlchemy-запросы к `scheme.*` из `routes/`); строка `:41` не упоминает `deployment/requirements-base.txt` и `deployment/requirements-test.txt`.
- **Устаревшие места в действующих ADR:**
  - `decisions/0025-native-pydantic-and-drop-options-schema.md:35, 40`: упоминаются удалённые в `0028` параметр `indexes` (`/indexes`) и `list[Annotated[int, Field(ge=0)]]`.
  - `decisions/0023-gunicorn-wsgi-server.md:8, 24, 30-35` и `decisions/0027-reproducible-env-db-bootstrap-and-healthcheck.md:8, 26`: в `0023` команда `CMD` приведена без `--worker-tmp-dir /dev/shm --no-control-socket`, команда e2e Gunicorn — без `--no-control-socket`, указан несуществующий `SLEEP` в `test_concurrency.py` (используется `GET_LOCK` + `processlist`); в обоих ADR `gunicorn`/`SQLAlchemy` отнесены к `requirements.txt`/`requirements-dev.txt` без `deployment/requirements-base.txt` (и без него в `files:`).
  - `decisions/0009-api-atomicity.md:25, 56, 59` (и комментарий `src/db/rows.py:73`): `READ COMMITTED` задаётся в `shared.init_db`, а не в `shared.get_session`; строка `PATCH /users/me` в таблице `:56` всё ещё упоминает удалённый тест «ошибка в значении», а строка `:59` не включает эндпоинты подписок/блокировок из `0024`.
  - `decisions/0014-feeds-rating-and-ignore-list.md:54`: чек-лист не отражает реализованные в `0028` расцеплённые фильтры дат и `include_nonsub=false` (остались сообщества/игнор сообществ и при необходимости пресеты периода).
- **Локальная установка `venv`:** `README.md:10-11` и `docs/dev-commands.md:6-7` указывают `python3 -m venv venv` вместо `.venv` (как в `Makefile:126` `make setup-dev`), из-за чего до правки `.gitignore` (`0111`) создание окружения ломает `guard.py`.

## Готово, когда
- Исправлены противоречия и команды в `.agents/skills/dailytelefrog-db-schema/SKILL.md`, `.agents/skills/dailytelefrog-self-review/SKILL.md` и `.agents/prompts/architectural-audit.md` (проверено, что команда `git diff` из `self-review` корректно работает при CWD = `server/`).
- Актуализированы `decisions/0009`, `0014`, `0023`, `0025`, `0027` (с сохранением истории решений по правилам `dailytelefrog-decisions`), комментарий в `src/db/rows.py:73`, а также `README.md` и `docs/dev-commands.md` (унифицировано с `.venv`).
- `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`) проходит.
