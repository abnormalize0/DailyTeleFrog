# Роадмап бэкенда DailyTeleFrog

Открытые задачи бэкенда (`server/issues/`) сгруппированы по 6 постоянным категориям в порядке исполнения. Внутри каждой категории задачи отсортированы по приоритету (`P0 → P1 → P2`) и зависимостям.

По запросу **«следующая задача»** выбирается первая открытая задача сверху вниз по категориям с учётом зависимостей (см. [issues/README.md](README.md)). Статус полного аудита перед продуктовым этапом: **BLOCKED** ([2026-12-21-full-audit-v1.md](audits/2026-12-21-full-audit-v1.md), `P0 = 0`, `P1 = 1`, `P2 = 21`).

**Обозначения в таблицах:**
- **Старт:** `auto` — готова к реализации без доп. развилок; `grill` — перед кодом нужен grill контракта и план; `decision` — в тикете есть открытые вопросы + grill.
- **Клиент (`client/`):** `none` — контракт API не меняется; `new` — новые эндпоинты/поля без поломки существующих; `breaking` — несовместимые изменения.

---

## 1. Блокеры: безопасность, доступ и целостность данных

| Приоритет | Задача | Зависимости | Старт | Клиент |
|---|---|---|---|---|
| P1 | [0149](0149-avoid-article-read-reserialization.md) — устранить 5-проходную пересериализацию `body` и `preview` при чтении статей (`AUD-20261221-0456784-001`) | — | `auto` | `none` |

---

## 2. Продуктовые фичи (Ядро платформы)

| Приоритет | Задача | Зависимости | Старт | Клиент |
|---|---|---|---|---|
| P1 | [0086](0086-public-user-profile-endpoint.md) — добавить публичный профиль пользователя `GET /users/{username}` | `0149` | `grill` | `new` |
| P1 | [0087](0087-article-edit-endpoint.md) — добавить редактирование статьи для главного автора | `0149` | `grill` | `new` |
| P1 | [0005](0005-article-drafts.md) — добавить черновики статей | `0087` | `decision` | `new` |
| P2 | [0003](0003-communities.md) — добавить сообщества | `0149` | `decision` | `new` |

---

## 3. Данные, схема БД и контракты API

| Приоритет | Задача | Зависимости | Старт | Клиент |
|---|---|---|---|---|
| P2 | [0150](0150-author-feed-composite-index.md) — расширить индекс `articles(author_username, is_deleted)` для ленты автора (`AUD-20261221-0456784-002`) | — | `auto` | `none` |
| P2 | [0151](0151-comments-rating-composite-index.md) — заменить одиночный индекс `comments(author_username)` на составной для `user.get_rating` (`AUD-20261221-0456784-003`) | — | `auto` | `none` |
| P2 | [0152](0152-strict-int-query-and-path-parsing.md) — ужесточить строгий ASCII-парсинг целых чисел в query и path (`AUD-20261221-0456784-004`) | — | `auto` | `none` |
| P2 | [0153](0153-comments-like-route-docstrings.md) — дополнить докстринги `api_comments_like_put` и `api_comments_like_delete` по ADR `0004` (`AUD-20261221-0456784-005`) | — | `auto` | `none` |

---

## 4. Инфраструктура, деплой и контроль качества

| Приоритет | Задача | Зависимости | Старт | Клиент |
|---|---|---|---|---|
| P2 | [0154](0154-tighten-import-linter-contracts.md) — усилить контракты `import-linter` для `api.routes` и новых модулей `db` (`AUD-20261221-0456784-006`) | — | `auto` | `none` |
| P2 | [0155](0155-vulture-exclude-unit-tests.md) — исключить unit-тесты из сканирования `vulture` и добавить `@field_validator` (`AUD-20261221-0456784-008`) | — | `auto` | `none` |
| P2 | [0156](0156-fix-guard-base-staged-and-quotepath.md) — исправить учёт staged-изменений при `--base` и не-ASCII путей в `quality/guard` (`AUD-20261221-0456784-015`, `017`) | — | `auto` | `none` |
| P2 | [0157](0157-guard-unittest-and-multiline-skips.md) — блокировать `unittest.skip*` и многострочный `from pytest import` в `quality/guard` (`AUD-20261221-0456784-016`) | — | `auto` | `none` |
| P2 | [0158](0158-wire-os-image-build-arg.md) — прокинуть `ARG OS_IMAGE` в `deployment/code_server.dockerfile` и `Makefile` (`AUD-20261221-0456784-018`) | — | `auto` | `none` |

---

## 5. Техдолг, тесты и документация

| Приоритет | Задача | Зависимости | Старт | Клиент |
|---|---|---|---|---|
| P2 | [0159](0159-deduplicate-sort-lengths-and-413.md) — устранить дубли `SortColumn`/`SortDirection`, парных длин колонок БД и проверки `413` (`AUD-20261221-0456784-007`) | — | `auto` | `none` |
| P2 | [0160](0160-fix-nested-list-too-long-message.md) — исправить сообщение ошибки `too_long` для вложенных списков в `src/api/validation.py` (`AUD-20261221-0456784-009`) | — | `auto` | `none` |
| P2 | [0161](0161-cleanup-dead-validation-branches.md) — удалить недостижимые ветви валидации в `make_not_blank_validator` и `text_rules.is_blank` (`AUD-20261221-0456784-010`) | — | `auto` | `none` |
| P2 | [0162](0162-sync-backend-docstrings-and-dead-status.md) — синхронизировать докстринги `backend` и убрать недостижимые проверки `status.is_error` (`AUD-20261221-0456784-011`) | — | `auto` | `none` |
| P2 | [0163](0163-strengthen-cors-preflight-assertions.md) — усилить ассерты CORS preflight (`Access-Control-Allow-Headers` и `assert_preflight_allows`) (`AUD-20261221-0456784-012`) | — | `auto` | `none` |
| P2 | [0164](0164-strengthen-e2e-read-and-feed-assertions.md) — усилить мягкие ассерты в e2e-тестах чтения профиля, статей и фильтров ленты (`AUD-20261221-0456784-013`) | — | `auto` | `none` |
| P2 | [0165](0165-restore-schema-in-test-init-db.md) — гарантировать восстановление схемы в `test_init_db_schema_creates_tables_idempotently` (`AUD-20261221-0456784-014`) | — | `auto` | `none` |
| P2 | [0166](0166-sync-adrs-0004-0025-0031.md) — синхронизировать принятые ADR `0004`, `0025` и `0031` с кодом и историей задач (`AUD-20261221-0456784-019`, `020`) | — | `auto` | `none` |
| P2 | [0167](0167-sync-test-env-and-dev-commands-e2e.md) — синхронизировать `make test-env` и `docs/dev-commands.md` для выборочного запуска e2e-тестов (`AUD-20261221-0456784-021`) | — | `auto` | `none` |
| P2 | [0168](0168-align-db-schema-skill-column-types.md) — актуализировать типы колонок и расположение `create_all` в скилле `dailytelefrog-db-schema` (`AUD-20261221-0456784-022`) | — | `auto` | `none` |

---

## 6. Оптимизации (только по данным профайлера)

*Открытых задач нет.*

---

Выполненные задачи хранятся в [`issues/done/`](done/).
