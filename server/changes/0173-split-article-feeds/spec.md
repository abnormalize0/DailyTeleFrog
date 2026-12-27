# Spec: 0173. Разделить получение ленты статей на три отдельных метода для конкретных лент

- **Целевая спецификация:** `server/specs/articles.md` *(плюс обновление текстовых ссылок на `GET /articles` в `server/specs/users.md` и `server/specs/README.md`)*
- **Связанные ADR:** `decisions/0004-rest-api.md`, `decisions/0005-soft-delete.md`, `decisions/0007-input-rules.md`, `decisions/0014-feeds-rating-and-ignore-list.md`, `decisions/0019-accepted-risks-and-open-backlog.md`, `decisions/0028-articles-feed-filters-and-cursor-pagination.md` *(переводится в `superseded` новым `decisions/0035-split-article-feeds.md`)*
- **Статус утверждения:** `draft` *(после утверждения **только пользователь** фиксирует `approved.sha256` командой `make approve-spec CHANGE=0173-split-article-feeds` по `proposal.md`, `spec.md` и `design.md` и коммитит его)*

## Пользовательский смысл разделения

Разделение на три отдельные ленты («Популярная», «Новая», «Своя лента») сделано для лучшего представления пользовательских сценариев и понятий на стороне сервера, чтобы из-за технического удобства не смешивать разную функциональность (рейтинг за период, общий поток свежего и персональные предпочтения) в одной универсальной точке входа:
- **«Популярная»** — читатель хочет найти лучшие и наиболее высоко оценённые статьи за интересующий его период (по умолчанию за последнюю неделю, либо за день, месяц, год или всё время); пока человек читает пост и листает дальше, граница выбранного периода фиксируется, чтобы посты на краю окна не пропадали;
- **«Новая»** — читатель хочет следить за общим потоком всех свежих публикаций сайта по мере их выхода;
- **«Своя лента»** — авторизованный читатель хочет видеть свежие статьи по своим личным предпочтениям и интересам (подписки на авторов и теги выступают текущим инструментом формирования этой ленты, который в дальнейшем может расширяться, не меняя саму цель пользователя).

Переключение направления сортировки (`ascending`/`descending`) в лентах бессмысленно — каждая лента читается строго в одном естественном порядке (сверху лучшие или самые свежие), поэтому параметры выбора поля и направления сортировки не поддерживаются.

## ADDED

### REQ-ART-011. Лента «Популярная» (`GET /articles/popular`)

- **Связь с AC:** `AC-01`, `AC-02`, `AC-05`, `AC-06`
- **GIVEN** читатель (гость или авторизованный пользователь) открывает ленту «Популярная» через `GET /articles/popular` с опциональными query-параметрами:
  - `limit`: целое `1..50` (по умолчанию `20`);
  - `cursor`: opaque-строка до `256` символов (`REQ-ART-007`);
  - `period`: одно из `["day", "week", "month", "year", "all"]` (по умолчанию `"week"`);
  - `lower_rating`, `upper_rating`, `include_tags`, `exclude_tags`, `include_authors`, `exclude_authors` — по общим правилам фильтрации (`REQ-ART-005`).
- **WHEN** запрос валиден (гость без заголовка `Authorization` или пользователь с валидным Bearer-токеном)
- **THEN** сервер возвращает `200 OK` с телом `{"articles": [...], "next_cursor": str | null, "has_more": bool}` (`REQ-ART-006`), отсортированным строго по `rating DESC, id DESC`
- **AND** нижний порог рейтинга не применяется: статьи с отрицательным рейтингом присутствуют внизу выдачи (если клиент сам не ограничил выборку через `lower_rating`)
- **AND** при первом запросе (без `cursor`) применяется включительная нижняя граница даты публикации `creation_date >= window_start` (до вычисления рейтинга), где `window_start = now - duration(period)` в миллисекундах для `"day"` (`24 часа` = `86 400 000` мс), `"week"` (`7 дней` = `604 800 000` мс), `"month"` (`30 дней` = `2 592 000 000` мс), `"year"` (`365 дней` = `31 536 000 000` мс), а для `"all"` нижняя граница даты не накладывается (`window_start = null`)
- **AND** при наличии следующей страницы (`has_more = true`) сервер фиксирует `period` и `window_start` внутри `next_cursor`; при последующих запросах с `cursor` используется зафиксированный `window_start` из курсора, а не новый `now - duration(period)`, чтобы статьи на нижней границе окна не выпадали во время листания
- **AND** для гостя `is_liked` и `is_disliked` равны `false`; для авторизованного пользователя применяются глобальный чёрный список (`REQ-ART-005`) и его личные флаги реакций; при переданном невалидном/пустом/истёкшем заголовке `Authorization` возвращается `401 /errors/invalid-token` (`"Missing or invalid token"`).

**Scenario Outline:** валидация специфичных для `GET /articles/popular` параметров
- **GIVEN** клиент отправляет `GET /articles/popular` с query-параметрами `<query>`
- **WHEN** сервер валидирует запрос до обращения к БД
- **THEN** сервер возвращает HTTP `<status>`, `type: "<error_type>"`, и ошибку по `<pointer>` с `detail: "<detail>"`

**Examples:**

| query | status | error_type | pointer | detail |
|---|---|---|---|---|
| `period=decade` | 422 | `/errors/validation` | `/period` | `must be one of ['day', 'week', 'month', 'year', 'all']` |
| `period=day&period=week` | 422 | `/errors/validation` | `/period` | `must not be repeated` |
| `lower_date=1000` | 422 | `/errors/validation` | `/lower_date` | `unknown field` |
| `upper_date=2000` | 422 | `/errors/validation` | `/upper_date` | `unknown field` |
| `sort_column=rating` | 422 | `/errors/validation` | `/sort_column` | `unknown field` |
| `sort_direction=ascending` | 422 | `/errors/validation` | `/sort_direction` | `unknown field` |
| `include_nonsub=false` | 422 | `/errors/validation` | `/include_nonsub` | `unknown field` |

### REQ-ART-012. Лента «Новая» (`GET /articles/new`)

- **Связь с AC:** `AC-01`, `AC-03`, `AC-05`, `AC-06`
- **GIVEN** читатель (гость или авторизованный пользователь) открывает ленту «Новая» через `GET /articles/new` с опциональными query-параметрами:
  - `limit`: целое `1..50` (по умолчанию `20`);
  - `cursor`: opaque-строка до `256` символов (`REQ-ART-007`);
  - `lower_date`, `upper_date`, `lower_rating`, `upper_rating`, `include_tags`, `exclude_tags`, `include_authors`, `exclude_authors` — по общим правилам фильтрации (`REQ-ART-005`).
- **WHEN** запрос валиден (гость без заголовка `Authorization` или пользователь с валидным Bearer-токеном)
- **THEN** сервер возвращает `200 OK` с телом `{"articles": [...], "next_cursor": str | null, "has_more": bool}` (`REQ-ART-006`), отсортированным строго по `creation_date DESC, id DESC`
- **AND** выборка выполняется без материализации промежуточной таблицы рейтинга и без `filesort` (индексный range-скан при пагинации, `REQ-ART-007`)
- **AND** для гостя `is_liked` и `is_disliked` равны `false`; для авторизованного пользователя применяются глобальный чёрный список (`REQ-ART-005`) и его личные флаги реакций; при переданном невалидном/пустом/истёкшем заголовке `Authorization` возвращается `401 /errors/invalid-token` (`"Missing or invalid token"`)
- **AND** передача `period`, `sort_column`, `sort_direction` или `include_nonsub` отклоняется с `422 /errors/validation` (`detail: "unknown field"`).

### REQ-ART-013. «Своя лента» по подпискам (`GET /articles/personal`)

- **Связь с AC:** `AC-01`, `AC-04`, `AC-05`, `AC-06`
- **GIVEN** пользователь открывает «Свою ленту» через `GET /articles/personal` с опциональными query-параметрами:
  - `limit`: целое `1..50` (по умолчанию `20`);
  - `cursor`: opaque-строка до `256` символов (`REQ-ART-007`);
  - `lower_date`, `upper_date`, `lower_rating`, `upper_rating`, `include_tags`, `exclude_tags`, `include_authors`, `exclude_authors` — по общим правилам фильтрации (`REQ-ART-005`).
- **WHEN** запрос отправлен без заголовка `Authorization` либо с невалидным/истёкшим Bearer-токеном (после успешной валидации query-параметров)
- **THEN** сервер возвращает `401 /errors/invalid-token` (`"Missing or invalid token"`)
- **WHEN** запрос отправлен с валидным Bearer-токеном и валидными query-параметрами
- **THEN** сервер читает подписки и чёрные списки пользователя согласованно в едином MVCC-снимке под `READ COMMITTED` и отбирает только активные статьи (`is_deleted = false`), у которых автор входит в `sub_users` ИЛИ хотя бы один тег входит в `sub_tags` (объединение `OR` без дубликатов статей)
- **AND** глобальный чёрный список пользователя имеет строгий приоритет над подписками (статья автора из ЧС скрыта, даже если пользователь подписан на один из её тегов; статья с тегом из ЧС скрыта, даже если пользователь подписан на её автора)
- **AND** если у пользователя нет ни одной подписки на авторов или теги, возвращается `200 OK` с `{"articles": [], "next_cursor": null, "has_more": false}`
- **AND** выдача отсортирована строго по `creation_date DESC, id DESC` без материализации промежуточной таблицы рейтинга и без `filesort` (`REQ-ART-007`), с форматом ответа `REQ-ART-006`
- **AND** передача `period`, `sort_column`, `sort_direction` или `include_nonsub` отклоняется с `422 /errors/validation` (`detail: "unknown field"`).

---

## MODIFIED

### REQ-ART-003. Чтение полной статьи (`GET /articles/{article_id}`)

- **Связь с AC:** `AC-05`, `AC-06`
- **Что меняется:** актуализируется ссылка в последнем пункте — вместо удалённого `GET /articles` указаны три эндпоинта лент.
- **GIVEN** существует активная (`is_deleted = false`) статья с `id = article_id`
- **WHEN** клиент (гость или залогиненный пользователь с валидным токеном) вызывает `GET /articles/{article_id}` без query-параметров и тела
- **THEN** поведение полностью сохраняется без изменений, а прямой доступ по `article_id` по-прежнему не блокируется чёрным списком вызывающего (ЧС действует в лентах статей `GET /articles/popular`, `GET /articles/new`, `GET /articles/personal`).

### REQ-ART-005. Общие правила фильтрации лент статей и приоритет чёрного списка

- **Связь с AC:** `AC-01`, `AC-02`, `AC-03`, `AC-04`, `AC-05`
- **Что меняется:** правила фильтрации и чёрного списка переносятся с удалённого `GET /articles` на три специализированных маршрута (`GET /articles/popular`, `GET /articles/new`, `GET /articles/personal`); удаляются параметры `include_nonsub`, `sort_column`, `sort_direction`; `lower_date`/`upper_date` применяются только на `GET /articles/new` и `GET /articles/personal`.
- **GIVEN** клиент вызывает одну из трёх лент (`GET /articles/popular`, `GET /articles/new`, `GET /articles/personal`) с допустимыми для неё опциональными query-параметрами:
  - `limit`: `1..50` (по умолчанию `20`), строгий канонический ASCII-формат целого числа (`REQ-SYS-005`);
  - `lower_rating`, `upper_rating` (на всех трёх лентах): 64-bit целые (`-2^63..2^63-1`), включительные (`>=`/`<=`) границы `rating` (на `/articles/new` и `/articles/personal` — без материализации промежуточной таблицы рейтинга и без `filesort`);
  - `lower_date`, `upper_date` (только на `/articles/new` и `/articles/personal`): 64-bit целые (`-2^63..2^63-1`), включительные (`>=`/`<=`) границы `creation_date` (мс);
  - `include_tags`, `exclude_tags` (на всех трёх лентах): до `30` строк (запрещены крайние пробельные/невидимые символы `x-no-edge-whitespace` и `\x00`; лимит 64 символа и `x-not-blank` к фильтрам не применяются);
  - `include_authors`, `exclude_authors` (на всех трёх лентах): до `30` строк.
- **WHEN** `lower_date > upper_date` (на `/new` или `/personal`) или `lower_rating > upper_rating` (на любой из трёх лент)
- **THEN** сервер возвращает `422 /errors/validation` с `errors: [{"pointer": "/lower_date", "detail": "must be less than or equal to upper_date"}]` или `[{"pointer": "/lower_rating", "detail": "must be less than or equal to upper_rating"}]` соответственно
- **WHEN** запрос валиден
- **THEN** в выборку попадают только активные статьи (`is_deleted = false`), удовлетворяющие одновременно всем правилам:
  - **Глобальный приоритет чёрного списка:** для авторизованного пользователя статьи от авторов из его `blocked_users` и статьи с любым тегом из его `blocked_tags` исключаются **всегда** и не могут быть возвращены через подписки (`GET /articles/personal`), `include_authors` или `include_tags`;
  - **Исключающие фильтры:** `exclude_tags` убирает статьи с любым из перечисленных тегов (сравнение MySQL `utf8mb4_0900_ai_ci`); `exclude_authors` убирает статьи указанных активных авторов;
  - **Включающие фильтры:** `include_tags` требует наличия у статьи **всех** перечисленных тегов (с учётом `utf8mb4_0900_ai_ci`: дубликаты вроде `["ёж", "еж"]` не ломают выборку); `include_authors` требует, чтобы автор статьи входил в список активных авторов;
  - **Скрытие авторства удалённых аккаунтов в фильтрах:** удалённые аккаунты (`is_deleted = true`) в `include_authors` и `exclude_authors` трактуются как несуществующие (не находятся и не исключаются фильтрами), при этом в ленте без этих фильтров их статьи отображаются с `author_preview: {"is_deleted": true}`.

### REQ-ART-006. Пакетная загрузка превью лент без чтения `body`

- **Связь с AC:** `AC-01`
- **Что меняется:** требование распространяется на все три маршрута лент (`GET /articles/popular`, `GET /articles/new`, `GET /articles/personal`) вместо удалённого `GET /articles`.
- **GIVEN** сервер отобрал страницу идентификаторов статей для `GET /articles/popular`, `GET /articles/new` или `GET /articles/personal`
- **WHEN** формируется ответ `200 OK` `{"articles": [...], "next_cursor": str | null, "has_more": bool}`
- **THEN** превью загружаются пакетно за константное число `O(1)` SQL-запросов без чтения тела статей `body`; каждая карточка содержит `id`, `title`, `creation_date`, `author_preview`, `article_preview` (проверяется как валидный JSON-объект RFC 8259 и встраивается без повторной сериализации), `likes`, `dislikes`, `rating`, `comments_count` (без удалённых комментариев), `tags`, `is_liked`, `is_disliked`
- **AND** статьи, мягко удалённые параллельной транзакцией между отбором идентификаторов и пакетной загрузкой превью под `READ COMMITTED`, пропускаются без ошибки `404`.

### REQ-ART-007. Дизъюнктивная keyset/cursor-пагинация лент статей

- **Связь с AC:** `AC-01`, `AC-02`, `AC-03`, `AC-04`, `AC-05`
- **Что меняется:** курсор привязывается к виду ленты (`popular` / `new` / `personal`), а для `popular` — также к `period` и зафиксированной нижней границе окна (`window_start`); направление сортировки всегда `descending` (поддержка `ascending` удалена).
- **GIVEN** клиент запрашивает порцию одной из трёх лент с `limit` и опциональным `cursor` (до `256` символов)
- **WHEN** `cursor` передан
- **THEN** сервер декодирует opaque base64url-строку без `=`:
  - для `new` и `personal` курсор кодирует вид ленты (`"new"` / `"personal"`), значение ключа сортировки `v` (`-2^63..2^63-1`) и `id` (`1..2147483647`);
  - для `popular` курсор кодирует вид ленты (`"popular"`), `period` (`"day" | "week" | "month" | "year" | "all"`), зафиксированную нижнюю границу окна `w` (`-2^63..2^63-1` для `day`/`week`/`month`/`year`, строго `null` для `all`), значение рейтинга `v` (`-2^63..2^63-1`) и `id` (`1..2147483647`);
  - при битом формате, невалидных типах/ключах, выходе `id`/`v`/`w` за границы либо несогласованности `w` с `p` (`p="all"` с не-`null` `w` или `p!="all"` с `w=null`) сервер возвращает `422 /errors/validation` с `errors: [{"pointer": "/cursor", "detail": "invalid cursor"}]`;
  - если курсор синтаксически и структурно валиден, но относится к другой ленте либо (для `popular`) к другому `period`, сервер возвращает `422 /errors/validation` с `errors: [{"pointer": "/cursor", "detail": "cursor does not match current feed parameters"}]`.
- **AND** пагинация выполняется без `OFFSET` по дизъюнктивному keyset-предикату по убыванию (`order_expr < v OR (order_expr = v AND id < cursor_id)`) со вторичным ключом `id DESC`, обеспечивая для `GET /articles/new` и `GET /articles/personal` индексный range-скан без `filesort`
- **AND** выборка читает `limit + 1` строк: если строк `> limit`, возвращаются первые `limit`, `has_more = true` и `next_cursor` по последней возвращённой строке; иначе `has_more = false` и `next_cursor = null`.

**Scenario Outline:** кросс-ленточная и кросс-периодная защита `cursor`
- **GIVEN** получен валидный `next_cursor` от запроса `<source_request>`
- **WHEN** клиент передаёт этот `cursor` в запрос `<target_request>`
- **THEN** сервер возвращает `422 /errors/validation` с `errors: [{"pointer": "/cursor", "detail": "cursor does not match current feed parameters"}]`

**Examples:**

| source_request | target_request |
|---|---|
| `GET /articles/new` | `GET /articles/personal` |
| `GET /articles/new` | `GET /articles/popular` |
| `GET /articles/personal` | `GET /articles/new` |
| `GET /articles/personal` | `GET /articles/popular` |
| `GET /articles/popular?period=day` | `GET /articles/new` |
| `GET /articles/popular?period=day` | `GET /articles/personal` |
| `GET /articles/popular?period=day` | `GET /articles/popular?period=week` |
| `GET /articles/popular?period=day` | `GET /articles/popular?period=all` |
| `GET /articles/popular?period=all` | `GET /articles/popular?period=day` |

### REQ-ART-010. Матрица доступа к операциям домена `articles` по реализованным ролям

- **Связь с AC:** `AC-01`, `AC-02`, `AC-03`, `AC-04`, `AC-05`
- **Что меняется:** две строки для `GET /articles` заменяются тремя строками для `GET /articles/popular`, `GET /articles/new` и `GET /articles/personal`.

**Scenario Outline:** доступ к эндпоинтам домена `articles`
- **GIVEN** существует активная статья автора `author` (и для столбца «игнор-лист» её автор или тег добавлены в чёрный список читателя)
- **WHEN** вызывается операция `<operation>` от имени каждой реализованной роли из столбцов таблицы
- **THEN** сервер отвечает согласно соответствующему столбцу роли

**Examples:**

| operation | гость | залогиненный (читатель) | автор статьи | пользователь с игнор-листом автора/тега |
|---|---|---|---|---|
| `POST /articles` | `401` | `201` + `Location` | `201` + `Location` | `201` + `Location` |
| `GET /articles/popular` | `200` (`is_liked/disliked=false`) | `200` (статья в ленте, если входит в `period`) | `200` (статья в ленте, если входит в `period`) | `200` (статья скрыта из ленты, даже при `include_authors`/`include_tags`) |
| `GET /articles/new` | `200` (`is_liked/disliked=false`) | `200` (статья в ленте) | `200` (статья в ленте) | `200` (статья скрыта из ленты, даже при `include_authors`/`include_tags`) |
| `GET /articles/personal` | `401` (`/errors/invalid-token`) | `200` (только по подпискам на авторов/теги) | `200` (только по подпискам на авторов/теги) | `200` (ЧС имеет приоритет над подписками и `include_*`) |
| `GET /articles/{id}` | `200` (`is_liked/disliked=false`) | `200` | `200` | `200` (прямой доступ по ID не скрывается ЧС) |
| `GET /articles/{id}/data` | `200` (`is_liked/disliked=false`) | `200` | `200` | `200` |
| `DELETE /articles/{id}` | `401` | `403` (активная) / `404` (удалённая) | `204` (идемпотентно) | `403` (активная) / `404` (удалённая) |
| `PUT /articles/{id}/like\|dislike` | `401` | `204` | `403` | `204` |
| `DELETE /articles/{id}/like\|dislike` | `401` | `204` | `204` (no-op) | `204` |

*(Нереализованные роли и механизмы из `ADR 0013`–`0017` — платный подписчик, приоритет `Платная подписка > Глобальный игнор-лист`, бан от автора, сообщества — в рамки задачи не входят.)*

---

## REMOVED

- **Единая лента `GET /articles` (`operationId: articles_get`)** — полностью удаляется в пользу трёх раздельных пользовательских лент `GET /articles/popular`, `GET /articles/new` и `GET /articles/personal` (`AC-01`), чтобы на стороне сервера не смешивать разную функциональность ради технического удобства. Поскольку публикация статьи (`POST /articles`) остаётся на пути `/articles`, вызов `GET /articles` возвращает `405 Method Not Allowed` (`application/problem+json`, `type: "about:blank"`, заголовок `Allow` содержит `POST`, `OPTIONS`, без `GET`).
- **Переключатели сортировки (`sort_column`, `sort_direction`, включая `ascending`) и флаг `include_nonsub`** — удаляются: в продуктовых лентах переключение направления `ascending`/`descending` бессмысленно, а источник и порядок публикаций однозначно задаются самой выбранной лентой.
- **Влияние на клиентов (`breaking`):** клиент обязан перейти на три новых маршрута, убрать удалённые параметры, передавать `period` вместо `lower_date`/`upper_date` на `/articles/popular` и сбрасывать `cursor` при переключении ленты или периода.
