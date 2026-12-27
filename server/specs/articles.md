# Домен `articles`: статьи, блочный контент, превью, ленты и реакции

Каноническая спецификация домена статей бэкенда DailyTeleFrog (`as-is`).
HTTP-схемы запросов и ответов находятся в [server/openapi.json](../openapi.json); архитектурные решения — в [decisions/0002-db-write-pattern-and-indexes.md](../decisions/0002-db-write-pattern-and-indexes.md), [0005](../decisions/0005-soft-delete.md), [0007](../decisions/0007-input-rules.md), [0008](../decisions/0008-anonymous-user.md), [0009](../decisions/0009-api-atomicity.md), [0014](../decisions/0014-feeds-rating-and-ignore-list.md), [0019](../decisions/0019-accepted-risks-and-open-backlog.md), [0026](../decisions/0026-unified-reaction-tables.md), [0032](../decisions/0032-content-limits-blocks-and-server-preview.md), [0035](../decisions/0035-split-article-feeds.md).

## Покрытие HTTP-операций (`articles`)

| Метод и путь | `operationId` | Авторизация | Требования (`REQ-ID`) |
|---|---|---|---|
| `POST /articles` | `articles_post` | `required` | `REQ-ART-001`, `REQ-ART-002`, `REQ-ART-010` |
| `GET /articles/popular` | `articles_popular_get` | `optional` | `REQ-ART-005`, `REQ-ART-006`, `REQ-ART-007`, `REQ-ART-010`, `REQ-ART-011` |
| `GET /articles/new` | `articles_new_get` | `optional` | `REQ-ART-005`, `REQ-ART-006`, `REQ-ART-007`, `REQ-ART-010`, `REQ-ART-012` |
| `GET /articles/personal` | `articles_personal_get` | `required` | `REQ-ART-005`, `REQ-ART-006`, `REQ-ART-007`, `REQ-ART-010`, `REQ-ART-013` |
| `GET /articles/{article_id}` | `articles_item_get` | `optional` | `REQ-ART-003`, `REQ-ART-010` |
| `DELETE /articles/{article_id}` | `articles_item_delete` | `required` | `REQ-ART-008`, `REQ-ART-010` |
| `GET /articles/{article_id}/data` | `articles_data_get` | `optional` | `REQ-ART-004`, `REQ-ART-010` |
| `PUT /articles/{article_id}/like` | `articles_like_put` | `required` | `REQ-ART-009`, `REQ-ART-010` |
| `DELETE /articles/{article_id}/like` | `articles_like_delete` | `required` | `REQ-ART-009`, `REQ-ART-010` |
| `PUT /articles/{article_id}/dislike` | `articles_dislike_put` | `required` | `REQ-ART-009`, `REQ-ART-010` |
| `DELETE /articles/{article_id}/dislike` | `articles_dislike_delete` | `required` | `REQ-ART-009`, `REQ-ART-010` |

## Пользовательский смысл разделения лент

Разделение на три отдельные ленты («Популярная», «Новая», «Своя лента») сделано для лучшего представления пользовательских сценариев и понятий на стороне сервера, чтобы из-за технического удобства не смешивать разную функциональность (рейтинг за период, общий поток свежего и персональные предпочтения) в одной универсальной точке входа:
- **«Популярная»** — читатель хочет найти лучшие и наиболее высоко оценённые статьи за интересующий его период (по умолчанию за последнюю неделю, либо за день, месяц, год или всё время); пока человек читает пост и листает дальше, граница выбранного периода фиксируется, чтобы посты на краю окна не пропадали;
- **«Новая»** — читатель хочет следить за общим потоком всех свежих публикаций сайта по мере их выхода;
- **«Своя лента»** — авторизованный читатель хочет видеть свежие статьи по своим личным предпочтениям и интересам (подписки на авторов и теги выступают текущим инструментом формирования этой ленты, который в дальнейшем может расширяться, не меняя саму цель пользователя).

Переключение направления сортировки (`ascending`/`descending`) в лентах бессмысленно — каждая лента читается строго в одном естественном порядке (сверху лучшие или самые свежие), поэтому параметры выбора поля и направления сортировки не поддерживаются.

## Роли доступа

Реализованные роли: **гость**, **залогиненный пользователь (читатель)**, **автор статьи**, **пользователь с игнор-листом** (чёрный список авторов и тегов).
Нереализованные роли и механизмы из `not-started` / `partial` ADR: платный подписчик и ранний доступ Dual-Date (`0013`, `0014`, `0015`), соавтор (`0015`), бан от автора (`0016`), роли и ленты сообществ (`0014`, `0017`), приоритет `Платная подписка > Глобальный игнор-лист` (`0014`), закладки и настройка стартовой ленты (`0014`), редактирование и черновики статей — **не реализовано**.

---

## Требования

### REQ-ART-001. Публикация статьи с блочным `body` и серверной сборкой `article_preview` (`POST /articles`)

- **GIVEN** авторизованный пользователь отправляет `POST /articles` с JSON-телом:
  - `title` (обязательно): 1–256 символов, хотя бы один видимый символ (`x-not-blank`), без управляющих символов (`\x00-\x1f\x7f`);
  - `body` (обязательно): массив от `1` до `64` объектов `{"type", "content"}` без лишних ключей (`content`: 1–2048 символов, `x-not-blank`);
  - `preview_text` (опционально, по умолчанию `""`): до `2048` символов, многострочный, пустая строка допустима при непустом `preview_image`, но непустая строка из одних пробельных/невидимых символов отклоняется (`x-not-blank`);
  - `preview_image` (опционально, по умолчанию `""`): `""` или валидный HTTP(S) URL до `2048` символов (`REQ-SYS-005`);
  - хотя бы одно из `preview_text` или `preview_image` должно быть непустым (иначе `422 /errors/validation` с `pointer: "/preview_text"`, `detail: "either preview_text or preview_image must be provided"`);
  - `tags` (опционально, по умолчанию `[]`): до `30` строк (каждая до `64` символов, `x-not-blank`, без управляющих символов и без крайних пробельных/невидимых символов `x-no-edge-whitespace`).
- **WHEN** валидация и запись проходят успешно
- **THEN** сервер сохраняет `body`, предсобранное превью `article_preview = {"text": preview_text, "image": preview_image}` (без чтения `body`), автора (владельца токена), серверную дату `creation_date` (мс с 1970 года), `is_deleted = false` и теги статьи (порядок тегов не гарантируется)
- **AND** возвращает `201 Created`, заголовок `Location: /articles/<article_id>` и тело `{"article_id": <int>}`
- **AND** уникальность `title` и число статей на автора не ограничиваются

**Scenario Outline:** правила валидации поля `content` блока в зависимости от `type`
- **GIVEN** в `POST /articles` передан блок с типом `<block_type>`
- **WHEN** сервер валидирует тело запроса
- **THEN** допустимость контента определяется правилом `<rule>`

**Examples:**

| block_type | rule |
|---|---|
| `text` | 1–2048 символов, `x-not-blank`, многострочный (`\n`, `\r`, `\t` разрешены) |
| `rating` | 1–2048 символов, `x-not-blank`, многострочный (`\n`, `\r`, `\t` разрешены) |
| `heading` | 1–2048 символов, `x-not-blank`, без управляющих символов `\x00-\x1f\x7f` (включая хвостовой `\n`, иначе `422` по `/body/<idx>/content`) |
| `video` | 1–2048 символов, валидный HTTP(S) URL (`REQ-SYS-005`, иначе `422` по `/body/<idx>/content`) |
| `image` | 1–2048 символов, валидный HTTP(S) URL (`REQ-SYS-005`, иначе `422` по `/body/<idx>/content`) |

### REQ-ART-002. Уникальность тегов статьи по `utf8mb4_0900_ai_ci` и атомарность публикации

- **GIVEN** авторизованный пользователь отправляет `POST /articles` с повторяющимися тегами в `tags` (в т.ч. отличающимися только регистром или диакритикой, например `["Game", "game"]` или `["ёж", "еж"]`)
- **WHEN** сервер сохраняет теги статьи (уникальность пары `(tag_name, article_id)` определяется в MySQL по `utf8mb4_0900_ai_ci`)
- **THEN** конфликт первичного ключа в MySQL откатывает всю транзакцию (`REQ-SYS-008`, статья не создаётся), а клиент получает `422 /errors/validation` с `detail: "Article tags must be unique"` и `errors: [{"pointer": "/tags", "detail": "must not contain duplicates"}]`
- **AND** при сбое записи тегов по любой другой ошибке БД статья также не сохраняется (атомарность [0009](../decisions/0009-api-atomicity.md))

### REQ-ART-003. Чтение полной статьи (`GET /articles/{article_id}`)

- **GIVEN** существует активная (`is_deleted = false`) статья с `id = article_id`
- **WHEN** клиент (гость без заголовка `Authorization` или авторизованный пользователь с валидным Bearer-токеном) вызывает `GET /articles/{article_id}` без тела запроса и с опциональным query-параметром `comments_sort` из набора `["rating", "newest"]` (по умолчанию `"rating"`)
- **THEN** сервер возвращает `200 OK` (`Content-Type: application/json`) с объектом `{"article": {creation_date, title, body, author_preview, article_preview, likes, dislikes, rating, comments_count, comments, is_liked, is_disliked, tags}}`
- **AND** `body` (JSON-массив блоков) и `article_preview` (`{"text", "image"}`) проверяются на синтаксическую валидность RFC 8259 (без `NaN`/`Infinity`) и встраиваются в HTTP-ответ без повторной десериализации/сериализации
- **AND** `(likes, dislikes)` читаются за один SQL-запрос (`rating = likes - dislikes`), `(is_liked, is_disliked)` читаются за один SQL-запрос (для гостя оба `false`), `comments_count` согласован с возвращённым деревом `comments` (без мягко удалённых комментариев), `comments` отсортировано согласно `comments_sort` (`REQ-CMT-004`), а `author_preview` обезличивается до `{"is_deleted": true}` при удалённом аккаунте автора (`REQ-USR-010`)
- **AND** прямой доступ по `article_id` для всех реализованных ролей (`REQ-ART-010`, `REQ-CMT-007`: гость, залогиненный читатель, автор статьи/комментария, пользователь с игнор-листом) поддерживается одинаково для обоих режимов `comments_sort` и не блокируется чёрным списком вызывающего (ЧС действует в лентах статей `GET /articles/popular`, `GET /articles/new`, `GET /articles/personal`)
- **AND** при валидных query-параметрах и переданном невалидном/пустом/истёкшем заголовке `Authorization` возвращается `401 /errors/invalid-token` (`"Missing or invalid token"`)
- **AND** при валидных query-параметрах и валидной (или отсутствующей) авторизации, если статья не существует или мягко удалена — возвращается `404 /errors/not-found` (`"Cannot find article with id: <article_id>"`).

**Scenario Outline:** валидация query-параметров и тела запроса `GET /articles/{article_id}` (приоритет `422 > 401 > 404`)
- **GIVEN** клиент отправляет `GET /articles/{article_id}` с query-строкой `<query>` и телом `<body>` (в т.ч. при несуществующем `article_id` или невалидном токене)
- **WHEN** сервер валидирует входные параметры запроса до проверки авторизации и обращения к БД
- **THEN** сервер возвращает HTTP `422`, `Content-Type: application/problem+json`, `type: "/errors/validation"`, `detail: "Wrong request parameters structure"` и элемент ошибки с `<pointer>` и `detail: "<error_detail>"`

**Examples:**

| query | body | pointer | error_detail |
|---|---|---|---|
| `comments_sort=oldest` | — | `/comments_sort` | `must be one of ['rating', 'newest']` |
| `comments_sort=RATING` | — | `/comments_sort` | `must be one of ['rating', 'newest']` |
| `comments_sort=` | — | `/comments_sort` | `must be one of ['rating', 'newest']` |
| `comments_sort=rating&comments_sort=newest` | — | `/comments_sort` | `must not be repeated` |
| `unknown=1` | — | `/unknown` | `unknown field` |
| — | `{"a": 1}` | `/a` | `unknown field` |
| — | `"raw"` | `""` | `request body is not allowed` |

### REQ-ART-004. Выборочное чтение метаданных статьи (`GET /articles/{article_id}/data`)

- **GIVEN** клиент вызывает `GET /articles/{article_id}/data?requested_data=...` (обязательный повторяемый параметр, не больше числа допустимых полей из набора: `likes`, `dislikes`, `rating`, `comments_count`, `creation_date`, `tags`, `is_liked`, `is_disliked`)
- **WHEN** статья существует и активна (`is_deleted = false`)
- **THEN** сервер дедуплицирует `requested_data` и возвращает `200 OK` только с запрошенными ключами (без чтения тела статьи `body`)
- **AND** при запросе `rating` или пары `likes`+`dislikes` счётчики читаются за один SQL-запрос (`rating = likes - dislikes`); при запросе пары `is_liked`+`is_disliked` флаги читаются за один SQL-запрос (для гостя оба `false`)
- **AND** если статья не существует или мягко удалена — возвращается `404 /errors/not-found`

### REQ-ART-005. Общие правила фильтрации лент статей и приоритет чёрного списка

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

- **GIVEN** сервер отобрал страницу идентификаторов статей для `GET /articles/popular`, `GET /articles/new` или `GET /articles/personal`
- **WHEN** формируется ответ `200 OK` `{"articles": [...], "next_cursor": str | null, "has_more": bool}`
- **THEN** превью загружаются пакетно за константное число `O(1)` SQL-запросов без чтения тела статей `body`; каждая карточка содержит `id`, `title`, `creation_date`, `author_preview`, `article_preview` (проверяется как валидный JSON-объект RFC 8259 и встраивается без повторной сериализации), `likes`, `dislikes`, `rating`, `comments_count` (без удалённых комментариев), `tags`, `is_liked`, `is_disliked`
- **AND** статьи, мягко удалённые параллельной транзакцией между отбором идентификаторов и пакетной загрузкой превью под `READ COMMITTED`, пропускаются без ошибки `404`

### REQ-ART-007. Дизъюнктивная keyset/cursor-пагинация лент статей

- **GIVEN** клиент запрашивает порцию одной из трёх лент с `limit` и опциональным `cursor` (до `256` символов)
- **WHEN** `cursor` передан
- **THEN** сервер декодирует opaque base64url-строку без `=`:
  - для `new` и `personal` курсор кодирует вид ленты (`"new"` / `"personal"`), значение ключа сортировки `v` (`-2^63..2^63-1`) и `id` (`1..2147483647`);
  - для `popular` курсор кодирует вид ленты (`"popular"`), `period` (`"day" | "week" | "month" | "year" | "all"`), зафиксированную нижнюю границу окна `w` (`-2^63..2^63-1` для `day`/`week`/`month`/`year`, строго `null` для `all`), значение рейтинга `v` (`-2^63..2^63-1`) и `id` (`1..2147483647`);
  - при битом формате, невалидных типах/ключах, выходе `id`/`v`/`w` за границы либо несогласованности `w` с `p` (`p="all"` с не-`null` `w` или `p!="all"` с `w=null`) сервер возвращает `422 /errors/validation` с `errors: [{"pointer": "/cursor", "detail": "invalid cursor"}]`;
  - если курсор синтаксически и структурно валиден, но относится к другой ленте либо (для `popular`) к другому `period`, сервер возвращает `422 /errors/validation` с `errors: [{"pointer": "/cursor", "detail": "cursor does not match current feed parameters"}]`.
- **AND** пагинация выполняется без `OFFSET` по дизъюнктивному keyset-предикату по убыванию (`order_expr < v OR (order_expr = v AND id < cursor_id)`) со вторичным ключом `id DESC`, обеспечивая для `GET /articles/new` и `GET /articles/personal` индексный range-скан без `filesort` (см. [0035](../decisions/0035-split-article-feeds.md))
- **AND** выборка читает `limit + 1` строк: если строк `> limit`, возвращаются первые `limit`, `has_more = true` и `next_cursor` по последней возвращённой строке; иначе `has_more = false` и `next_cursor = null`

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

### REQ-ART-008. Мягкое удаление статьи (`DELETE /articles/{article_id}`)

- **GIVEN** авторизованный пользователь вызывает `DELETE /articles/{article_id}` без query-параметров и тела
- **WHEN** проверяются существование статьи, её `is_deleted` и авторство (без загрузки тела статьи `body`)
- **THEN**:
  - для автора активной статьи выставляется `is_deleted = true`, ответ `204 No Content`;
  - повторный вызов автором на уже удалённую статью идемпотентно возвращает `204 No Content`;
  - посторонний пользователь для активной статьи получает `403 /errors/forbidden` (`"User cannot delete someone else's article"`);
  - для несуществующей статьи либо уже удалённой статьи при вызове не-автором возвращается `404 /errors/not-found` (не раскрывая факт существования удалённой статьи);
  - после удаления сама статья, её `data`, комментарии (`GET /comments/{id}`, `/comments/{id}/data`, `DELETE /comments/{id}`, реакции на комментарии), реакции и теги скрыты (`404` / отсутствуют в лентах), а её реакции и реакции её комментариев исключаются из рейтинга авторов.

### REQ-ART-009. Взаимоисключающие реакции на статью (`PUT`/`DELETE /articles/{article_id}/like`, `/dislike`)

- **GIVEN** авторизованный пользователь вызывает `PUT` или `DELETE` на `/articles/{article_id}/like` или `/articles/{article_id}/dislike` (без query-параметров и тела)
- **WHEN** выполняется операция над взаимоисключающей реакцией (составной `PRIMARY KEY` по `(article_id, username)`, бинарная `utf8mb4_0900_bin` и `CHECK`-ограничение типа реакции в MySQL, см. [0026](../decisions/0026-unified-reaction-tables.md))
- **THEN**:
  - для несуществующей или мягко удалённой статьи любой `PUT`/`DELETE` возвращает `404 /errors/not-found`;
  - `PUT /like` или `PUT /dislike` на собственную статью возвращает `403 /errors/forbidden` (`"User cannot like or dislike their own article"`);
  - `PUT /like` на чужую активную статью атомарно устанавливает `'like'` через upsert (снимая существующий дизлайк, повторный `PUT` идемпотентен) и возвращает `204 No Content`; `PUT /dislike` действует симметрично;
  - `DELETE /like` и `DELETE /dislike` на активной статье (включая собственную статью и случай отсутствия реакции) идемпотентно удаляют только указанный тип реакции (снятие лайка не затрагивает дизлайк и наоборот) и возвращают `204 No Content`.

### REQ-ART-010. Матрица доступа к операциям домена `articles` по реализованным ролям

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

### REQ-ART-011. Лента «Популярная» (`GET /articles/popular`)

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
