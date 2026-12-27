# Домен `comments`: комментарии, дерево ответов, мягкое удаление и реакции

Каноническая спецификация домена комментариев бэкенда DailyTeleFrog (`as-is`).
HTTP-схемы запросов и ответов находятся в [server/openapi.json](../openapi.json); архитектурные решения — в [decisions/0002-db-write-pattern-and-indexes.md](../decisions/0002-db-write-pattern-and-indexes.md), [0005](../decisions/0005-soft-delete.md), [0007](../decisions/0007-input-rules.md), [0008](../decisions/0008-anonymous-user.md), [0009](../decisions/0009-api-atomicity.md), [0016](../decisions/0016-comments-inline-and-author-bans.md), [0019](../decisions/0019-accepted-risks-and-open-backlog.md), [0026](../decisions/0026-unified-reaction-tables.md), [0029](../decisions/0029-comment-resource-get-contract.md), [0032](../decisions/0032-content-limits-blocks-and-server-preview.md).

## Покрытие HTTP-операций (`comments`)

| Метод и путь | `operationId` | Авторизация | Требования (`REQ-ID`) |
|---|---|---|---|
| `POST /articles/{article_id}/comments` | `articles_comments_post` | `required` | `REQ-CMT-001`, `REQ-CMT-007` |
| `GET /comments/{comment_id}` | `comments_item_get` | `optional` | `REQ-CMT-002`, `REQ-CMT-007` |
| `DELETE /comments/{comment_id}` | `comments_item_delete` | `required` | `REQ-CMT-005`, `REQ-CMT-007` |
| `GET /comments/{comment_id}/data` | `comments_data_get` | `optional` | `REQ-CMT-003`, `REQ-CMT-007` |
| `PUT /comments/{comment_id}/like` | `comments_like_put` | `required` | `REQ-CMT-006`, `REQ-CMT-007` |
| `DELETE /comments/{comment_id}/like` | `comments_like_delete` | `required` | `REQ-CMT-006`, `REQ-CMT-007` |
| `PUT /comments/{comment_id}/dislike` | `comments_dislike_put` | `required` | `REQ-CMT-006`, `REQ-CMT-007` |
| `DELETE /comments/{comment_id}/dislike` | `comments_dislike_delete` | `required` | `REQ-CMT-006`, `REQ-CMT-007` |

## Роли доступа

Реализованные роли: **гость**, **залогиненный пользователь (посторонний)**, **автор комментария**, **автор статьи**, **пользователь с игнор-листом** (бэкенд не скрывает комментарии авторов из чёрного списка — клиентская заглушка с кнопкой «Показать» относится к фронтенду в [0016](../decisions/0016-comments-inline-and-author-bans.md)).
Нереализованные роли и механизмы из `not-started` / `partial` ADR: платный подписчик (`0013`, `0015`), бан от автора (`0016`), модератор сообщества и админ (`0016`, `0017`), инлайн-комментарии и редактирование комментария `PATCH /comments/{id}` в ограниченном окне (`0016`) — **не реализовано**.

---

## Требования

### REQ-CMT-001. Добавление комментария или ответа (`POST /articles/{article_id}/comments`)

- **GIVEN** авторизованный пользователь отправляет `POST /articles/{article_id}/comments` с JSON-телом:
  - `text` (обязательно): 1–2048 символов, хотя бы один видимый символ (`x-not-blank`), многострочный (`\n`, `\r`, `\t` разрешены);
  - `parent` (обязательно): целое число в диапазоне `-1..2147483647` (32-bit `INT`), где `-1` обозначает корневой комментарий (в БД хранится как `NULL`), а положительное значение — `id` родительского комментария.
- **WHEN** статья с `article_id` существует и не удалена, а `parent == -1` либо `parent` указывает на существующий неудалённый комментарий **этой же** статьи
- **THEN** сервер создаёт комментарий с автором (владельцем токена), серверной датой `creation_date` (мс с 1970 года), `is_deleted = false`
- **AND** возвращает `201 Created`, заголовок `Location: /comments/<comment_id>` и тело `{"id": <comment_id>}`

- **GIVEN** статья `article_id` не существует или мягко удалена
- **WHEN** вызывается `POST /articles/{article_id}/comments`
- **THEN** сервер возвращает `404 /errors/not-found` (`"Cannot find article with id: <article_id>"`)

- **GIVEN** статья `article_id` существует и активна, но `parent != -1` и указывает на несуществующий, мягко удалённый либо принадлежащий **другой** статье комментарий (в т.ч. `parent == 0`)
- **WHEN** вызывается `POST /articles/{article_id}/comments`
- **THEN** сервер возвращает `422 /errors/validation` с `detail: "Cannot find comment with id: <parent>"` и `errors: [{"pointer": "/parent", "detail": "Cannot find comment with id: <parent>"}]`

### REQ-CMT-002. Чтение полного ресурса комментария (`GET /comments/{comment_id}`)

- **GIVEN** клиент вызывает `GET /comments/{comment_id}` без query-параметров и тела (опциональная авторизация)
- **WHEN** комментарий существует и его статья не удалена (`is_deleted = false`)
- **THEN**:
  - для **активного** комментария возвращается `200 OK` с плоским объектом **без поля `answers`** (см. [0029](../decisions/0029-comment-resource-get-contract.md)): `id`, `article_id`, `parent_id` (`-1` для корневого), `is_deleted: false`, `author_preview` (полное превью либо `{"is_deleted": true}` при удалённом аккаунте автора комментария, `REQ-USR-010`), `text`, `creation_date`, согласованные `likes`, `dislikes`, `rating = likes - dislikes` (один SQL-запрос) и `is_liked`, `is_disliked` (один SQL-запрос; для гостя оба `false`);
  - для **мягко удалённого** комментария возвращается `200 OK` с обезличенной структурной заглушкой `{"id", "article_id", "parent_id", "is_deleted": true}` без `author_preview`, `text`, `creation_date` и реакций.
- **WHEN** комментарий не существует либо его статья мягко удалена (независимо от статуса самого комментария)
- **THEN** сервер возвращает `404 /errors/not-found` (`"Cannot find comment with id: <comment_id>"`)

### REQ-CMT-003. Выборочное чтение метаданных комментария (`GET /comments/{comment_id}/data`)

- **GIVEN** клиент вызывает `GET /comments/{comment_id}/data?requested_data=...` (опциональная авторизация; обязательный повторяемый параметр, не больше числа допустимых полей из набора: `likes`, `dislikes`, `rating`, `creation_date`, `is_liked`, `is_disliked`)
- **WHEN** комментарий существует и его статья активна
- **THEN**:
  - для **активного** комментария сервер дедуплицирует `requested_data` и возвращает `200 OK` только с запрошенными ключами (согласованный одиночный SQL-запрос для `rating` или пары `likes`+`dislikes`, а также для пары `is_liked`+`is_disliked`; для гостя флаги `false`);
  - для **мягко удалённого** комментария возвращается `200 OK` с телом `{"is_deleted": true}` независимо от состава `requested_data`.
- **WHEN** комментарий не существует либо его статья мягко удалена
- **THEN** сервер возвращает `404 /errors/not-found` (`"Cannot find comment with id: <comment_id>"`)

### REQ-CMT-004. Дерево комментариев и его сортировка внутри `GET /articles/{article_id}`

- **GIVEN** клиент запрашивает `GET /articles/{article_id}` для активной статьи с опциональным режимом сортировки `comments_sort` (`"rating"` по умолчанию либо `"newest"`)
- **WHEN** бэкенд загружает и собирает поле `article.comments`
- **THEN** структура узлов и ресурсные инварианты сохраняются:
  - комментарии статьи загружаются индексным сканом без `filesort`, а авторы активных комментариев, счётчики реакций (единый MVCC-снимок под `READ COMMITTED`, `rating = likes - dislikes`) и флаги реакций вызывающего загружаются пакетно за `O(1)` SQL-запросов независимо от числа комментариев и авторов;
  - если у статьи нет активных комментариев (комментариев нет вообще либо все комментарии мягко удалены), таблицы авторов и реакций не опрашиваются;
  - сборка дерева, сортировка всех уровней, подсчёт `comments_count` и JSON-сериализация выполняются **итеративно без рекурсии**, поэтому сервер без `RecursionError` обрабатывает ветки произвольной глубины (отсутствие серверного лимита глубины — принятый риск [0019](../decisions/0019-accepted-risks-and-open-backlog.md));
  - каждый активный узел содержит `id`, `parent_id` (`-1` у корней), `is_deleted: false`, `answers`, `author_preview`, `text`, `creation_date`, `likes`, `dislikes`, `rating`, `is_liked`, `is_disliked` (для гостя оба флага `false`);
  - каждый мягко удалённый узел содержит строго `{"id", "parent_id", "is_deleted": true, "answers": [...]}` без `author_preview`, `text`, `creation_date`, `likes`, `dislikes`, `rating`, `is_liked`, `is_disliked`: дочерние ответы на него сохраняются, но сам узел не входит в `comments_count`.

**Scenario Outline:** правила сортировки уровней дерева комментариев по режиму `comments_sort`
- **GIVEN** у активной статьи есть многоуровневое дерево комментариев с активными узлами (разных рейтингов, включая положительные, `0`, отрицательные и ничьи по рейтингу и `creation_date`) и мягко удалёнными заглушками (в т.ч. с реакциями, поставленными до удаления, и с дочерними ветками `answers`)
- **WHEN** клиент запрашивает `GET /articles/{article_id}` с режимом `<comments_sort>`
- **THEN** корневые узлы (`parent_id = -1`) упорядочены по ключу `<root_order>`
- **AND** вложенные ответы `answers` на **каждом** уровне вложенности (включая `answers` активных узлов, `answers` мягко удалённых заглушек и ответы на ответы) упорядочены по ключу `<answers_order>`
- **AND** мягко удалённая заглушка участвует в сортировке своего уровня по правилу `<deleted_rule>`

**Examples:**

| comments_sort | root_order | answers_order | deleted_rule |
|---|---|---|---|
| `rating` (или не передан) | `rating DESC, creation_date DESC, id DESC` | `rating DESC, creation_date DESC, id DESC` | эффективный рейтинг `0` (старые реакции до удаления не учитываются и не раскрываются), tie-breaker `creation_date DESC, id DESC` |
| `newest` | `creation_date DESC, id DESC` (свежие ответы внутри ветки не поднимают старый корень) | `creation_date DESC, id DESC` (единый порядок на каждом уровне дерева: свежие ответы выше) | фактическая `creation_date` и `id` комментария (`creation_date DESC, id DESC` на каждом уровне) |

- **GIVEN** у активной статьи есть корневой комментарий `A` (`rating = +2`, `creation_date = 1000`), корневой комментарий `B` (`rating = +2`, `creation_date = 2000`), корневой комментарий `C` (`rating = 0`, `creation_date = 3000`) и корневой комментарий `D` (`rating = -1`, `creation_date = 500`)
- **WHEN** клиент вызывает `GET /articles/{article_id}` без параметра либо с `comments_sort=rating`
- **THEN** порядок корней равен `[B, A, C, D]`
- **WHEN** клиент вызывает `GET /articles/{article_id}?comments_sort=newest`
- **THEN** порядок корней равен `[C, B, A, D]` независимо от наличия более свежих ответов внутри ветки `D`.

- **GIVEN** на одном уровне дерева есть активный комментарий `P` (`rating = +1`, `creation_date = 2000`), мягко удалённый комментарий `X` (`is_deleted = true`, `creation_date = 1000`, до удаления имел `+3` лайка и имеет активные ответы `X1` с `rating = -1` и `X2` с `rating = +2`), активный комментарий `Z` (`rating = 0`, `creation_date = 1500`) и активный комментарий `N` (`rating = -1`, `creation_date = 500`)
- **WHEN** клиент вызывает `GET /articles/{article_id}?comments_sort=rating`
- **THEN** порядок узлов на этом уровне равен `[P, Z, X, N]` (при равном рейтинге `0` более новый `Z` с `creation_date = 1500` идёт выше удалённой заглушки `X` с `creation_date = 1000`, а `X` остаётся выше `N` с `-1`, не поднимаясь к `+3`), узел `X` остаётся обезличенной заглушкой с `answers = [X2, X1]`
- **WHEN** клиент вызывает `GET /articles/{article_id}?comments_sort=newest`
- **THEN** на любом уровне дерева (как корневом, так и вложенном) порядок равен `[P, Z, X, N]` (`creation_date DESC, id DESC`), а `X.answers` упорядочены по тому же правилу (`creation_date DESC, id DESC`).

- **GIVEN** у активной статьи есть только мягко удалённые комментарии (нет ни одного активного комментария): корни `D1` (`creation_date = 1000`) и `D2` (`creation_date = 2000`) с вложенными удалёнными ответами `D2_a` (`creation_date = 2100`) и `D2_b` (`creation_date = 2200`)
- **WHEN** клиент вызывает `GET /articles/{article_id}?comments_sort=newest`
- **THEN** сервер возвращает корни в порядке `[D2, D1]`, вложенные ответы `D2.answers` в порядке `[D2_b, D2_a]`, `comments_count == 0`, и не выполняет SQL-запросы к таблицам авторов и реакций.

### REQ-CMT-005. Мягкое удаление комментария строго автором статьи (`DELETE /comments/{comment_id}`)

- **GIVEN** авторизованный пользователь вызывает `DELETE /comments/{comment_id}` без query-параметров и тела
- **WHEN** сервер проверяет существование комментария, активность его статьи и авторство статьи
- **THEN**:
  - удалить комментарий может **только автор статьи** (самоудаление автором комментария запрещено, [0016](../decisions/0016-comments-inline-and-author-bans.md), [0019](../decisions/0019-accepted-risks-and-open-backlog.md));
  - при успехе выставляется `is_deleted = true` и возвращается `204 No Content`; повторный вызов автором статьи идемпотентно возвращает `204 No Content` (пока статья не удалена);
  - если статья мягко удалена или комментарий не существует — возвращается `404 /errors/not-found` даже автору статьи;
  - если комментарий уже удалён, любой пользователь кроме автора статьи (в т.ч. автор самого комментария) получает `404 /errors/not-found` вместо `403`, не раскрывая факт существования комментария;
  - после удаления в дереве остаётся обезличенная заглушка без указания удалившего, ветка ответов сохраняется, ответы (`POST /articles/{id}/comments`) на него отклоняются с `422`, реакции на него дают `404`, а его прежние реакции исключаются из рейтинга автора комментария (`REQ-USR-009`).

### REQ-CMT-006. Взаимоисключающие реакции на комментарий (`PUT`/`DELETE /comments/{comment_id}/like`, `/dislike`)

- **GIVEN** авторизованный пользователь вызывает `PUT` или `DELETE` на `/comments/{comment_id}/like` или `/comments/{comment_id}/dislike` (без query-параметров и тела)
- **WHEN** выполняется операция над взаимоисключающей реакцией (составной `PRIMARY KEY` по `(comment_id, username)`, бинарная `utf8mb4_0900_bin` и `CHECK`-ограничение типа реакции в MySQL, см. [0026](../decisions/0026-unified-reaction-tables.md))
- **THEN**:
  - для несуществующего комментария, мягко удалённого комментария или комментария мягко удалённой статьи любой `PUT`/`DELETE` возвращает `404 /errors/not-found`;
  - `PUT /like` или `PUT /dislike` на собственный комментарий возвращает `403 /errors/forbidden` (`"User cannot like or dislike their own comment"`);
  - `PUT /like` на чужой активный комментарий атомарно устанавливает `'like'` через upsert (снимая существующий дизлайк, повторный `PUT` идемпотентен) и возвращает `204 No Content`; `PUT /dislike` действует симметрично;
  - `DELETE /like` и `DELETE /dislike` на активном комментарии (включая собственный комментарий и случай отсутствия реакции) идемпотентно удаляют только указанный тип реакции (снятие лайка не затрагивает дизлайк и наоборот) и возвращают `204 No Content`.

### REQ-CMT-007. Матрица доступа к операциям домена `comments` по реализованным ролям

**Scenario Outline:** доступ к эндпоинтам домена `comments`
- **GIVEN** существует активная статья автора `article_author` с активным комментарием автора `commenter`
- **WHEN** вызывается операция `<operation>` от имени каждой реализованной роли из столбцов таблицы
- **THEN** сервер отвечает согласно соответствующему столбцу роли

**Examples:**

| operation | гость | посторонний залогиненный | автор комментария (`commenter`) | автор статьи (`article_author`) | пользователь с игнор-листом `commenter` |
|---|---|---|---|---|---|
| `POST /articles/{id}/comments` | `401` | `201` + `Location` | `201` + `Location` | `201` + `Location` | `201` + `Location` |
| `GET /comments/{id}` | `200` (`is_liked/disliked=false`) | `200` | `200` | `200` | `200` (бэкенд не скрывает текст) |
| `GET /comments/{id}/data` | `200` (`is_liked/disliked=false`) | `200` | `200` | `200` | `200` |
| `DELETE /comments/{id}` (активный) | `401` | `403 /errors/forbidden` | `403 /errors/forbidden` | `204` (`is_deleted=true`) | `403 /errors/forbidden` |
| `DELETE /comments/{id}` (уже удалённый, статья активна) | `401` | `404 /errors/not-found` | `404 /errors/not-found` | `204` (идемпотентно) | `404 /errors/not-found` |
| `PUT /comments/{id}/like\|dislike` | `401` | `204` | `403 /errors/forbidden` | `204` (чужой) / `403` (свой) | `204` |
| `DELETE /comments/{id}/like\|dislike` | `401` | `204` | `204` (no-op) | `204` | `204` |
