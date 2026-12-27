---
id: 0174
title: Добавить сортировку комментариев по рейтингу в GET /articles/{id}
areas: [api, db, comments, tests]
date: 2026-12-26
priority: P1
spec_required: true
recommended_model: sonnet
---

# 0174. Добавить сортировку комментариев по рейтингу в `GET /articles/{id}`

## Цель

Реализовать в `GET /articles/{article_id}` сортировку дерева комментариев по рейтингу (`likes - dislikes`, режим по умолчанию) и по новизне корневых комментариев через опциональный query-параметр `comments_sort=rating|newest` в соответствии с [decisions/0016-comments-inline-and-author-bans.md](../../decisions/0016-comments-inline-and-author-bans.md), с детерминированным tie-breaker, итеративной сборкой/сортировкой/сериализацией без рекурсии и `O(1)` числом SQL-запросов.

## Контекст и проблема

Сейчас (`REQ-CMT-004` в `server/specs/comments.md`, `REQ-ART-003` в `server/specs/articles.md`) дерево комментариев в `GET /articles/{article_id}` всегда возвращается в фиксированном хронологическом порядке `creation_date ASC, id ASC`, а сам маршрут `GET /articles/{article_id}` не принимает query-параметров.

При этом в принятом [decisions/0016-comments-inline-and-author-bans.md](../../decisions/0016-comments-inline-and-author-bans.md) зафиксировано продуктовое требование: нижняя лента комментариев по умолчанию сортируется **по рейтингу**, а опция **«по новизне»** сортирует строго по времени создания корневого комментария, чтобы свежие ответы не поднимали старую ветку.

## Инварианты

- Сборка дерева комментариев, сортировка уровней, подсчёт `comments_count` и JSON-сериализация выполняются **итеративно без рекурсии** (`ADR 0019`, `REQ-CMT-004`).
- Загрузка комментариев, авторов и реакций сохраняет сложность `O(1)` SQL-запросов (без N+1 на каждый узел дерева) и индексный порядок выборки комментариев статьи без `filesort`; если активных комментариев у статьи нет (включая статьи только с удалёнными заглушками), таблицы авторов и реакций не опрашиваются.
- Рейтинг активного комментария вычисляется по единой формуле `likes - dislikes` из согласованного MVCC-снимка реакций под `READ COMMITTED` (`ADR 0026`).
- Порядок узлов детерминирован на каждом уровне:
  - при `comments_sort=rating` (по умолчанию): на **каждом** уровне дерева (и корни, и вложенные `answers` на любой глубине) — `(rating DESC, creation_date DESC, id DESC)`;
  - при `comments_sort=newest`: на **каждом** уровне дерева (и корни, и вложенные `answers` на любой глубине) — `(creation_date DESC, id DESC)`; свежие ответы внутри ветки не поднимают старый корневой комментарий, так как каждый узел сортируется по собственному `creation_date`.
- Мягко удалённый комментарий (`is_deleted: true`) сохраняется в дереве как обезличенная структурная заглушка строго с полями `{id, parent_id, is_deleted: true, answers: [...]}` (без автора, текста, даты и реакций), не входит в `comments_count` и не теряет дочернюю ветку `answers` (`ADR 0005`):
  - в режиме `rating` заглушка участвует в сортировке своего уровня с эффективным рейтингом `0` (нейтральная позиция без раскрытия прежних реакций до удаления, tie-breaker `creation_date DESC, id DESC`);
  - в режиме `newest` заглушка остаётся на своём хронологическом месте по собственным `creation_date` и `id` (`creation_date DESC, id DESC` на каждом уровне);
  - дочерние ответы внутри `answers` заглушки сортируются по правилам текущего `comments_sort`.
- Приоритет обработки ошибок на `GET /articles/{article_id}`: валидация параметров `422 /errors/validation` (без тихого фолбэка на дефолт, `ADR 0011`) → проверка опциональной авторизации `401 /errors/invalid-token` (`REQ-AUTH-007`) → существование/активность статьи `404 /errors/not-found`.
- Для неавторизованных запросов `is_liked` и `is_disliked` всегда равны `false`; прямой доступ по `article_id` и видимость комментариев авторов из игнор-листа не меняются (`REQ-ART-003`, `REQ-ART-010`, `REQ-CMT-007`).

## Область изменений

- Целевые спецификации: `server/specs/comments.md` (`REQ-CMT-004`) и `server/specs/articles.md` (`REQ-ART-003`).
- Маршруты, схемы и OpenAPI: `server/src/api/routes/articles_item.py`, `server/src/api/schemas/articles.py`, `server/src/api/schemas/__init__.py`, `server/src/api/registry.py`, `server/openapi.json`.
- Слой `backend` / `db`: `server/src/backend.py`, `server/src/db/comment.py`.
- Тесты: unit-тесты в `src/db/tests/test_comment.py`, e2e-тесты в `tests/routes/test_articles_item.py` (включая согласованное обновление существующих тестов порядка в этих двух файлах через `ALLOW_TEST_CHANGES_PATHS`, см. `design.md`).
- Релевантные ADR к синхронизации при закрытии: `decisions/0016-comments-inline-and-author-bans.md` (отметка реализации сортировки комментариев по рейтингу и новизне корня) и `decisions/0019-accepted-risks-and-open-backlog.md` (фиксация открытого вопроса о возможности отвечать на мягко удалённые комментарии).

## Ограничения

- Инлайн-комментарии, `PATCH /comments/{id}` (окно редактирования) и баны от автора из `ADR 0016` в эту задачу **не входят**.
- Текущие правила для мягко удалённого комментария в других методах не меняются: реакции на него по-прежнему запрещены (`404`, `REQ-CMT-006`), ответы на него в `POST /articles/{article_id}/comments` по-прежнему отклоняются (`422`, `ADR 0005`, `REQ-CMT-001`). Возможность отвечать на удалённые комментарии осознанно оставлена открытым вопросом и переносится в бэклог `decisions/0019-accepted-risks-and-open-backlog.md`.
- Схема БД (таблицы `comments`, `comment_reactions`) не меняется; сортировка выполняется итеративно в памяти поверх уже загруженных строк и пакетно посчитанных реакций.
- **Влияние на клиента (`breaking`):** меняется порядок комментариев по умолчанию в `GET /articles/{article_id}` (`rating DESC` вместо `creation_date ASC`) и добавляется опциональный query-параметр `comments_sort=rating|newest`; структура объекта `article` и узлов `comments` не меняется. Клиент (`client/`) в рамках этой задачи не изменяется.

## Контракт API

- **Маршрут:** `GET /articles/{article_id}` (`operationId: articles_item_get`, `auth: optional`).
- **Query-параметры:**
  - `comments_sort` (опционально, по умолчанию `"rating"`): допустимые значения `"rating" | "newest"`.
  - Любое другое значение, повтор параметра (`comments_sort=rating&comments_sort=newest`), неизвестный query-параметр или наличие тела запроса отклоняются с `422 /errors/validation` (`detail: "Wrong request parameters structure"` и точный `errors: [{"pointer", "detail"}]`).
- **Ответ `200 OK`:** схема `ArticleItemResponse` без изменения состава полей; порядок элементов в `article.comments` и всех вложенных `answers` определяется значением `comments_sort`.
- **Права доступа:** без изменений относительно `REQ-ART-010` и `REQ-CMT-007` (гость, залогиненный читатель, автор статьи/комментария, пользователь с игнор-листом — `200 OK`; невалидный/истёкший `Authorization` — `401 /errors/invalid-token`; отсутствующая или мягко удалённая статья — `404 /errors/not-found`).
- **OpenAPI:** в `server/openapi.json` для `GET /articles/{article_id}` добавляется опциональный query-параметр `comments_sort` с `enum: ["rating", "newest"]` и `default: "rating"`.

## Критерии приёмки

- [ ] AC-01. `GET /articles/{article_id}` при `comments_sort=rating` и без параметра сортирует комментарии на каждом уровне дерева по `(rating DESC, creation_date DESC, id DESC)`, а при `comments_sort=newest` — на каждом уровне дерева (и корни, и вложенные `answers`) по `(creation_date DESC, id DESC)` без поднятия старой ветки свежими ответами.
- [ ] AC-02. Сортировка корректно обрабатывает многоуровневые ветки ответов, отрицательный рейтинг, ничьи по рейтингу и дате, а также мягко удалённые заглушки: в `rating` заглушка получает эффективный рейтинг `0` без раскрытия старых реакций, в `newest` остаётся на своём хронологическом месте (включая статьи без активных комментариев), остаётся обезличенной, не входит в `comments_count`, а её ветка `answers` сохраняется и сортируется по активному режиму.
- [ ] AC-03. Query-параметр `comments_sort` (`rating | newest`, default `rating`) описан в Pydantic-схеме и `server/openapi.json`; невалидное значение, повтор параметра, неизвестные query-параметры и тело запроса возвращают `422 /errors/validation` с точным `pointer` и `detail` (до проверки `401` и `404`).
- [ ] AC-04. Сохраняются итеративность сборки, сортировки, подсчёта `comments_count` и JSON-сериализации дерева (без рекурсии и `RecursionError`), `O(1)` число SQL-запросов без `filesort` и пропуск запросов к авторам/реакциям при отсутствии активных комментариев.
- [ ] AC-05. Покрыто unit- и e2e-тестами (включая негативные и граничные сценарии: отрицательный рейтинг, ничьи по рейтингу и дате, многоуровневые ветки, удалённая заглушка с прежними реакциями и ответами, статья только из заглушек в режиме `newest`, невалидный/повторённый/неизвестный query-параметр, тело запроса, невалидный токен `401`, гость vs авторизованный).
- [ ] AC-06. Контракт синхронизирован в `server/openapi.json` (`make openapi`), `server/specs/comments.md` (`REQ-CMT-004`), `server/specs/articles.md` (`REQ-ART-003`), а также в `decisions/0016-comments-inline-and-author-bans.md` и `decisions/0019-accepted-risks-and-open-backlog.md`.

## Проверочные сценарии

- AC-01. Статья с корневыми комментариями рейтингов `-1`, `0`, `+2` (ранний), `+2` (поздний) и вложенными ответами 2+ уровней с разными рейтингами и датами → `GET /articles/{id}` (без параметра и с `comments_sort=rating`) возвращает на каждом уровне `rating DESC, creation_date DESC, id DESC`; `GET /articles/{id}?comments_sort=newest` возвращает на каждом уровне (и корни, и вложенные `answers`) `creation_date DESC, id DESC` (свежий ответ в старой ветке не поднимает её).
- AC-02. Ветка содержит активный комментарий с рейтингом `+1`, мягко удалённый комментарий (на который до удаления было поставлено `+2` лайка) с дочерними ответами разных рейтингов, активный комментарий с рейтингом `0` (позже удалённого) и активный комментарий с рейтингом `-1` → в `rating` порядок `[+1, active(0), deleted(0), -1]`, заглушка не содержит `text`/`author_preview`/`creation_date`/`likes`/`dislikes`/`rating`, не учитывается в `comments_count`, её дочерние `answers` отсортированы по рейтингу; в `newest` заглушка стоит по своей `creation_date`, включая статью из одних удалённых корней.
- AC-03. `GET /articles/{id}?comments_sort=oldest`, `?comments_sort=RATING`, `?comments_sort=`, `?comments_sort=rating&comments_sort=newest`, `?unknown=1` и `GET` с JSON-телом → `422 /errors/validation` с точным `pointer` и `detail` (даже при невалидном токене и несуществующем `article_id`); при валидном `comments_sort` и невалидном токене → `401 /errors/invalid-token`; при несуществующей статье → `404 /errors/not-found`.
- AC-04. Глубокая ветка комментариев (500+ / 1100+ уровней) в обоих режимах `rating` и `newest` не вызывает `RecursionError`; число SQL-запросов остаётся постоянным при росте числа комментариев и авторов, SQL чтения комментариев не использует `Using filesort`, а для статьи только из удалённых комментариев таблицы авторов и реакций не опрашиваются.

## Перед закрытием

1. Выполнить `make openapi`, форматирование `black`, `make verify` и полный `make test`.
2. Пройти независимое ревью (`dailytelefrog-self-review`).
3. Перенести изменения поведения в `server/specs/comments.md`, `server/specs/articles.md`, обновить `decisions/0016-comments-inline-and-author-bans.md` и добавить открытый вопрос про ответы на удалённые комментарии в `decisions/0019-accepted-risks-and-open-backlog.md`.
4. Удалить папку `server/changes/0174-comment-rating-sorting/` и строку из `server/changes/ROADMAP.md`; вывести в финальном отчёте в чате таблицу доказательств AC и проверенные аналоги и предложить короткое однострочное сообщение коммита `#174 <короткая фраза>`.
