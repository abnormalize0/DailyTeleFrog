# Spec: 0174. Сортировка комментариев по рейтингу и новизне в `GET /articles/{id}`

- **Целевая спецификация:** `server/specs/comments.md`, `server/specs/articles.md`
- **Связанные ADR:** `decisions/0005-soft-delete.md`, `decisions/0011-validation-422-and-pointer-detail.md`, `decisions/0016-comments-inline-and-author-bans.md`, `decisions/0019-accepted-risks-and-open-backlog.md`, `decisions/0026-unified-reaction-tables.md`
- **Статус утверждения:** `draft` *(после утверждения **только пользователь** фиксирует `approved.sha256` командой `make approve-spec CHANGE=0174-comment-rating-sorting` по `proposal.md`, `spec.md` и `design.md` и коммитит его)*

## MODIFIED

### REQ-ART-003. Чтение полной статьи (`GET /articles/{article_id}`)

- **Связь с AC:** `AC-01`, `AC-03`, `AC-05`, `AC-06`
- **Что меняется:** в `GET /articles/{article_id}` добавляется опциональный query-параметр `comments_sort` со значениями `"rating"` (по умолчанию) и `"newest"`; порядок узлов в возвращаемом дереве `article.comments` определяется правилами `REQ-CMT-004`.

- **GIVEN** существует активная (`is_deleted = false`) статья с `id = article_id`
- **WHEN** клиент (гость без заголовка `Authorization` или авторизованный пользователь с валидным Bearer-токеном) вызывает `GET /articles/{article_id}` без тела запроса и с опциональным query-параметром `comments_sort` из набора `["rating", "newest"]` (по умолчанию `"rating"`)
- **THEN** сервер возвращает `200 OK` (`Content-Type: application/json`) с объектом `{"article": {creation_date, title, body, author_preview, article_preview, likes, dislikes, rating, comments_count, comments, is_liked, is_disliked, tags}}`
- **AND** `body` (JSON-массив блоков) и `article_preview` (`{"text", "image"}`) проверяются на синтаксическую валидность RFC 8259 (без `NaN`/`Infinity`) и встраиваются в HTTP-ответ без повторной десериализации/сериализации
- **AND** `(likes, dislikes)` читаются за один SQL-запрос (`rating = likes - dislikes`), `(is_liked, is_disliked)` читаются за один SQL-запрос (для гостя оба `false`), `comments_count` согласован с возвращённым деревом `comments` (без мягко удалённых комментариев), `comments` отсортировано согласно `comments_sort` (`REQ-CMT-004`), а `author_preview` обезличивается до `{"is_deleted": true}` при удалённом аккаунте автора (`REQ-USR-010`)
- **AND** прямой доступ по `article_id` для всех реализованных ролей (`REQ-ART-010`, `REQ-CMT-007`: гость, залогиненный читатель, автор статьи/комментария, пользователь с игнор-листом) поддерживается одинаково для обоих режимов `comments_sort` и не блокируется чёрным списком вызывающего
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

### REQ-CMT-004. Дерево комментариев и его сортировка внутри `GET /articles/{article_id}`

- **Связь с AC:** `AC-01`, `AC-02`, `AC-04`, `AC-05`, `AC-06`
- **Что меняется:** вместо фиксированного хронологического порядка `creation_date ASC, id ASC` на каждом уровне дерево комментариев сортируется согласно `comments_sort` (`"rating"` по умолчанию либо `"newest"`), с детерминированным tie-breaker и нейтральной позицией `rating = 0` для мягко удалённых заглушек в режиме `"rating"`.

- **GIVEN** клиент запрашивает `GET /articles/{article_id}` для активной статьи с режимом сортировки `comments_sort` (`"rating"` по умолчанию или `"newest"`)
- **WHEN** бэкенд загружает и собирает поле `article.comments`
- **THEN** структура узлов и ресурсные инварианты сохраняются:
  - комментарии статьи загружаются индексным сканом без `filesort`, а авторы активных комментариев, счётчики реакций (единый MVCC-снимок под `READ COMMITTED`, `rating = likes - dislikes`) и флаги реакций вызывающего загружаются пакетно за `O(1)` SQL-запросов независимо от числа комментариев и авторов;
  - если у статьи нет активных комментариев (комментариев нет вообще либо все комментарии мягко удалены), таблицы авторов и реакций не опрашиваются;
  - сборка дерева, сортировка всех уровней, подсчёт `comments_count` и JSON-сериализация выполняются **итеративно без рекурсии**, поэтому сервер без `RecursionError` обрабатывает ветки произвольной глубины (отсутствие серверного лимита глубины — принятый риск `ADR 0019`);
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
