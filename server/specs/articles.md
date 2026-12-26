# Домен `articles`: статьи, блочный контент, превью, лента и реакции

Каноническая спецификация домена статей бэкенда DailyTeleFrog (`as-is`).
HTTP-схемы запросов и ответов находятся в [server/openapi.json](../openapi.json); архитектурные решения — в [decisions/0002-db-write-pattern-and-indexes.md](../decisions/0002-db-write-pattern-and-indexes.md), [0005](../decisions/0005-soft-delete.md), [0007](../decisions/0007-input-rules.md), [0008](../decisions/0008-anonymous-user.md), [0009](../decisions/0009-api-atomicity.md), [0014](../decisions/0014-feeds-rating-and-ignore-list.md), [0019](../decisions/0019-accepted-risks-and-open-backlog.md), [0026](../decisions/0026-unified-reaction-tables.md), [0028](../decisions/0028-articles-feed-filters-and-cursor-pagination.md), [0032](../decisions/0032-content-limits-blocks-and-server-preview.md).

## Покрытие HTTP-операций (`articles`)

| Метод и путь | `operationId` | Авторизация | Требования (`REQ-ID`) |
|---|---|---|---|
| `POST /articles` | `articles_post` | `required` | `REQ-ART-001`, `REQ-ART-002`, `REQ-ART-010` |
| `GET /articles` | `articles_get` | `optional` (`required` при `include_nonsub=false`) | `REQ-ART-005`, `REQ-ART-006`, `REQ-ART-007`, `REQ-ART-010` |
| `GET /articles/{article_id}` | `articles_item_get` | `optional` | `REQ-ART-003`, `REQ-ART-010` |
| `DELETE /articles/{article_id}` | `articles_item_delete` | `required` | `REQ-ART-008`, `REQ-ART-010` |
| `GET /articles/{article_id}/data` | `articles_data_get` | `optional` | `REQ-ART-004`, `REQ-ART-010` |
| `PUT /articles/{article_id}/like` | `articles_like_put` | `required` | `REQ-ART-009`, `REQ-ART-010` |
| `DELETE /articles/{article_id}/like` | `articles_like_delete` | `required` | `REQ-ART-009`, `REQ-ART-010` |
| `PUT /articles/{article_id}/dislike` | `articles_dislike_put` | `required` | `REQ-ART-009`, `REQ-ART-010` |
| `DELETE /articles/{article_id}/dislike` | `articles_dislike_delete` | `required` | `REQ-ART-009`, `REQ-ART-010` |

## Роли доступа

Реализованные роли: **гость**, **залогиненный пользователь (читатель)**, **автор статьи**, **пользователь с игнор-листом** (чёрный список авторов и тегов).
Нереализованные роли и механизмы из `not-started` / `partial` ADR: платный подписчик и ранний доступ Dual-Date (`0013`, `0014`, `0015`), соавтор (`0015`), бан от автора (`0016`), роли и ленты сообществ (`0014`, `0017`), приоритет `Платная подписка > Глобальный игнор-лист` (`0014`), закладки и пресеты периода (`0014`), редактирование и черновики статей — **не реализовано**.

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
- **WHEN** клиент (гость или залогиненный пользователь с валидным токеном) вызывает `GET /articles/{article_id}` без query-параметров и тела
- **THEN** сервер возвращает `200 OK` с объектом `{"article": {creation_date, title, body, author_preview, article_preview, likes, dislikes, rating, comments_count, comments, is_liked, is_disliked, tags}}`
- **AND** `body` (JSON-массив блоков) и `article_preview` (`{"text", "image"}`) проверяются на синтаксическую валидность RFC 8259 (без `NaN`/`Infinity`) и встраиваются в HTTP-ответ без повторной десериализации/сериализации
- **AND** `(likes, dislikes)` читаются за один SQL-запрос (`rating = likes - dislikes`), `(is_liked, is_disliked)` читаются за один SQL-запрос (для гостя оба `false`), `comments_count` согласован с возвращённым деревом `comments` (без удалённых комментариев), а `author_preview` обезличивается до `{"is_deleted": true}` при удалённом аккаунте автора (`REQ-USR-010`)
- **AND** если статья не существует или мягко удалена — возвращается `404 /errors/not-found` (`"Cannot find article with id: <article_id>"`)
- **AND** прямой доступ по `article_id` не блокируется чёрным списком вызывающего (ЧС действует в ленте `GET /articles`)

### REQ-ART-004. Выборочное чтение метаданных статьи (`GET /articles/{article_id}/data`)

- **GIVEN** клиент вызывает `GET /articles/{article_id}/data?requested_data=...` (обязательный повторяемый параметр, не больше числа допустимых полей из набора: `likes`, `dislikes`, `rating`, `comments_count`, `creation_date`, `tags`, `is_liked`, `is_disliked`)
- **WHEN** статья существует и активна (`is_deleted = false`)
- **THEN** сервер дедуплицирует `requested_data` и возвращает `200 OK` только с запрошенными ключами (без чтения тела статьи `body`)
- **AND** при запросе `rating` или пары `likes`+`dislikes` счётчики читаются за один SQL-запрос (`rating = likes - dislikes`); при запросе пары `is_liked`+`is_disliked` флаги читаются за один SQL-запрос (для гостя оба `false`)
- **AND** если статья не существует или мягко удалена — возвращается `404 /errors/not-found`

### REQ-ART-005. Лента статей, фильтрация и приоритет чёрного списка (`GET /articles`)

- **GIVEN** клиент вызывает `GET /articles` с опциональными query-параметрами:
  - `limit`: `1..50` (по умолчанию `20`);
  - `cursor`: opaque-строка до `256` символов (`REQ-ART-007`);
  - `include_nonsub`: `bool` (по умолчанию `true`);
  - `sort_column`: `"creation_date"` (по умолчанию) или `"rating"`;
  - `sort_direction`: `"descending"` (по умолчанию) или `"ascending"`;
  - `lower_date`, `upper_date`: 64-bit целые (`-2^63..2^63-1`), включительные (`>=`/`<=`) границы `creation_date` (мс), применяются при **любом** `sort_column` (при `sort_column="rating"` — до вычисления рейтинга);
  - `lower_rating`, `upper_rating`: 64-bit целые (`-2^63..2^63-1`), включительные (`>=`/`<=`) границы `rating`, применяются при **любом** `sort_column` (при `sort_column="creation_date"` — без материализации промежуточной таблицы рейтинга и без `filesort`);
  - `include_tags`, `exclude_tags`: до `30` строк (запрещены только крайние пробельные/невидимые символы `x-no-edge-whitespace` и `\x00`; лимит 64 символа и `x-not-blank` к фильтрам не применяются);
  - `include_authors`, `exclude_authors`: до `30` строк.
- **WHEN** `lower_date > upper_date` или `lower_rating > upper_rating`
- **THEN** сервер возвращает `422 /errors/validation` по `/lower_date` или `/lower_rating`
- **WHEN** `include_nonsub=false` передан без валидного Bearer-токена
- **THEN** сервер возвращает `401 /errors/invalid-token` (`"Missing or invalid token"`)
- **WHEN** запрос валиден
- **THEN** в выборку попадают только активные статьи (`is_deleted = false`), удовлетворяющие одновременно всем правилам:
  - **Глобальный приоритет чёрного списка:** для авторизованного пользователя статьи от авторов из его `blocked_users` и статьи с любым тегом из его `blocked_tags` исключаются **всегда** и не могут быть возвращены через `include_nonsub=false`, `include_authors` или `include_tags`;
  - **Исключающие фильтры:** `exclude_tags` убирает статьи с любым из перечисленных тегов (сравнение MySQL `utf8mb4_0900_ai_ci`); `exclude_authors` убирает статьи указанных активных авторов;
  - **Включающие фильтры:** `include_tags` требует наличия у статьи **всех** перечисленных тегов (с учётом `utf8mb4_0900_ai_ci`: дубликаты вроде `["ёж", "еж"]` не ломают выборку); `include_authors` требует, чтобы автор статьи входил в список активных авторов;
  - **Подписки (`include_nonsub=false`):** дополнительно остаются только статьи, чей автор входит в `sub_users` ИЛИ хотя бы один тег входит в `sub_tags` (подписки и чёрные списки читаются согласованно в едином MVCC-снимке под `READ COMMITTED`); если у пользователя нет ни одной подписки, возвращается `{"articles": [], "next_cursor": null, "has_more": false}`;
  - **Скрытие авторства удалённых аккаунтов в фильтрах:** удалённые аккаунты (`is_deleted = true`) в `include_authors` и `exclude_authors` трактуются как несуществующие (не находятся и не исключаются фильтрами), при этом в общей ленте без этих фильтров их статьи отображаются с `author_preview: {"is_deleted": true}`.

### REQ-ART-006. Пакетная загрузка превью ленты без чтения `body`

- **GIVEN** сервер отобрал страницу идентификаторов статей для `GET /articles`
- **WHEN** формируется ответ `200 OK` `{"articles": [...], "next_cursor": str | null, "has_more": bool}`
- **THEN** превью загружаются пакетно за константное число `O(1)` SQL-запросов без чтения тела статей `body`; каждая карточка содержит `id`, `title`, `creation_date`, `author_preview`, `article_preview` (проверяется как валидный JSON-объект RFC 8259 и встраивается без повторной сериализации), `likes`, `dislikes`, `rating`, `comments_count` (без удалённых комментариев), `tags`, `is_liked`, `is_disliked`
- **AND** статьи, мягко удалённые параллельной транзакцией между отбором идентификаторов и пакетной загрузкой превью под `READ COMMITTED`, пропускаются без ошибки `404`

### REQ-ART-007. Дизъюнктивная keyset/cursor-пагинация `GET /articles`

- **GIVEN** клиент запрашивает порцию ленты `GET /articles` с параметрами `sort_column`, `sort_direction`, `limit` и опциональным `cursor`
- **WHEN** `cursor` передан
- **THEN** сервер декодирует opaque base64url-строку без `=` в JSON `{"s", "d", "v", "id"}` (`1 <= id <= 2147483647`, `-2^63 <= v <= 2^63-1`); при битом формате или выходе за границы возвращает `422` по `/cursor` (`"invalid cursor"`), при несовпадении `s`/`d` с текущими `sort_column`/`sort_direction` — `422` по `/cursor` (`"cursor does not match current sort parameters"`)
- **AND** пагинация выполняется без `OFFSET` по дизъюнктивному keyset-предикату со вторичным ключом `id` в том же направлении сортировки (`order_expr < v OR (order_expr = v AND id < cursor_id)` для `descending`; `>` для `ascending`), обеспечивая при `sort_column="creation_date"` индексный range-скан без `filesort` (см. [0028](../decisions/0028-articles-feed-filters-and-cursor-pagination.md))
- **AND** выборка читает `limit + 1` строк: если строк `> limit`, возвращаются первые `limit`, `has_more = true` и `next_cursor` по последней возвращённой строке; иначе `has_more = false` и `next_cursor = null`

### REQ-ART-008. Мягкое удаление статьи (`DELETE /articles/{article_id}`)

- **GIVEN** авторизованный пользователь вызывает `DELETE /articles/{article_id}` без query-параметров и тела
- **WHEN** проверяются существование статьи, её `is_deleted` и авторство (без загрузки тела статьи `body`)
- **THEN**:
  - для автора активной статьи выставляется `is_deleted = true`, ответ `204 No Content`;
  - повторный вызов автором на уже удалённую статью идемпотентно возвращает `204 No Content`;
  - посторонний пользователь для активной статьи получает `403 /errors/forbidden` (`"User cannot delete someone else's article"`);
  - для несуществующей статьи либо уже удалённой статьи при вызове не-автором возвращается `404 /errors/not-found` (не раскрывая факт существования удалённой статьи);
  - после удаления сама статья, её `data`, комментарии (`GET /comments/{id}`, `/comments/{id}/data`, `DELETE /comments/{id}`, реакции на комментарии), реакции и теги скрыты (`404` / отсутствуют в ленте), а её реакции и реакции её комментариев исключаются из рейтинга авторов.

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
| `GET /articles` (`include_nonsub=true`) | `200` (`is_liked/disliked=false`) | `200` (статья в ленте) | `200` (статья в ленте) | `200` (статья скрыта из ленты, даже при `include_authors`/`include_tags`) |
| `GET /articles?include_nonsub=false` | `401` | `200` (только по подпискам) | `200` (только по подпискам) | `200` (ЧС имеет приоритет над подписками) |
| `GET /articles/{id}` | `200` (`is_liked/disliked=false`) | `200` | `200` | `200` (прямой доступ по ID не скрывается ЧС) |
| `GET /articles/{id}/data` | `200` (`is_liked/disliked=false`) | `200` | `200` | `200` |
| `DELETE /articles/{id}` | `401` | `403` (активная) / `404` (удалённая) | `204` (идемпотентно) | `403` (активная) / `404` (удалённая) |
| `PUT /articles/{id}/like\|dislike` | `401` | `204` | `403` | `204` |
| `DELETE /articles/{id}/like\|dislike` | `401` | `204` | `204` (no-op) | `204` |
