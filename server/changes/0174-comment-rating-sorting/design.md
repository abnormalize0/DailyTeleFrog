# Design: 0174. Сортировка комментариев по рейтингу и новизне в `GET /articles/{id}`

## 1. Архитектура по слоям

- **`src/api/schemas/articles.py` и `src/api/schemas/__init__.py`:** добавляется строгая query-модель для `GET /articles/{article_id}` с опциональным полем `comments_sort` допустимых значений `"rating" | "newest"` (по умолчанию `"rating"`), запрещающая лишние поля и невалидные значения. Ответ `ArticleItemResponse` и структура `CommentTreeNodeResponse` не меняются.
- **`src/api/routes/articles_item.py` и `src/api/registry.py`:**
  - в `RouteContract` для `GET /articles/<int:article_id>` (`articles_item_get`) регистрируется новая `query_model`;
  - обработчик `GET /articles/<int:article_id>` разбирает query-строку через единый `parse_query` (с автоматическим запретом тела запроса и повтора скалярного параметра) до открытия сессии БД и проверки авторизации, затем передаёт выбранный режим сортировки в `backend.get_article`.
- **`src/backend.py`:** `get_article` принимает параметр режима сортировки комментариев (со значением по умолчанию `"rating"`) и пробрасывает его в `comment.from_article`. Подсчёт `comments_count` остаётся итеративным по собранному дереву и не зависит от порядка узлов.
- **`src/db/comment.py`:** `from_article` и сборка дерева (`answers`) принимают режим сортировки (`"rating"` по умолчанию или `"newest"`):
  - исходный SQL-запрос чтения комментариев статьи сохраняется в прежнем индексном порядке `creation_date ASC, id ASC` без `filesort`;
  - сортировка списков узлов выполняется итеративно в памяти поверх уже загруженных строк и пакетно собранных `likes_by_id`/`dislikes_by_id` (с использованием метаданных исходных строк `creation_date` и `id`, поскольку в словаре мягко удалённой заглушки поле `creation_date` отсутствует);
  - для мягко удалённых узлов эффективный рейтинг при сортировке в режиме `"rating"` равен `0` (их прежние строки в `comment_reactions` не загружаются);
  - ранний выход при отсутствии активных комментариев (`not active_author_usernames`) также учитывает режим сортировки, чтобы статьи, содержащие только удалённые заглушки, возвращали все уровни дерева в порядке `creation_date DESC, id DESC` при `comments_sort=newest`, по-прежнему не обращаясь к таблицам `users` и `comment_reactions`.
- **`src/db/scheme/`:** без изменений (таблицы `comments` и `comment_reactions`, ограничения и индексы не меняются).

## 2. Жизненный цикл транзакции и конкурентность

- `GET /articles/{article_id}` — строго read-only операция без записей в БД; выполняется в одной сессии `with get_session() as session:` под `READ COMMITTED` с одним `session.commit()` (или `session.rollback()` при ошибке) в слое маршрута (`ADR 0009`).
- Блокировки `FOR UPDATE` / `FOR SHARE` не используются (`ADR 0019`, §1.1).
- Пакетный подсчёт `likes_by_id`/`dislikes_by_id` для всех активных комментариев статьи выполняется одним `SELECT ... GROUP BY` по `comment_reactions` в едином MVCC-снимке (`ADR 0026`), поэтому рейтинг `likes - dislikes`, используемый при сортировке узлов, гарантированно совпадает с полями `likes`, `dislikes` и `rating` в возвращаемом JSON-дереве.

## 3. Обработка ошибок

| Условие | `ErrorType` | HTTP | `detail` / `pointer` |
|---|---|---|---|
| `comments_sort` вне `["rating", "newest"]` (в т.ч. пустая строка, иной регистр) | `InvalidParameters` | 422 | `detail: "Wrong request parameters structure"`, `pointer: "/comments_sort"`, `detail: "must be one of ['rating', 'newest']"` |
| Повтор `comments_sort` в query-строке | `InvalidParameters` | 422 | `pointer: "/comments_sort"`, `detail: "must not be repeated"` |
| Неизвестный query-параметр или JSON-объект в теле запроса | `InvalidParameters` | 422 | `pointer: "/<key>"`, `detail: "unknown field"` |
| Непустое не-объектное тело запроса | `InvalidParameters` | 422 | `pointer: ""`, `detail: "request body is not allowed"` |
| Невалидный/истёкший заголовок `Authorization` (при валидных query-параметрах) | `InvalidToken` | 401 | `"Missing or invalid token"` |
| Статья не найдена или мягко удалена | `NotFound` | 404 | `"Cannot find article with id: <article_id>"` |

## 4. Производительность и объём чтения

- **Число SQL-запросов:** остаётся `O(1)` от числа комментариев и авторов (как сейчас: 1 запрос на комментарии статьи + при наличии активных комментариев 1 пакетный запрос авторов, 1 пакетный агрегат реакций и 1 запрос личных реакций для авторизованного пользователя; при отсутствии активных комментариев запросы к `users` и `comment_reactions` пропускаются).
- **Индексы и `EXPLAIN`:** основной запрос комментариев статьи продолжает использовать существующий составной индекс `ix_comments_article_id_creation_date_id` (`WHERE article_id = ? ORDER BY creation_date ASC, id ASC`) без `Using filesort` (подтверждается существующим тестом плана в `src/db/tests/test_scheme.py`).
- **Сложность в памяти:** итеративная сборка и сортировка каждого списка детей по `children_by_parent` работает без рекурсии и за `O(N log N)` по общему числу комментариев статьи (`sum(k_i log k_i) <= N log N`).

## 5. Рассмотренные альтернативы

- **Выбранный подход — итеративная сортировка в памяти поверх уже загруженных строк и пакетного агрегата реакций:** сохраняет текущий индексный SQL без `filesort` и без коррелированных подзапросов рейтинга на строку, гарантирует совпадение рейтинга сортировки с отданными `likes`/`dislikes`/`rating` в одном MVCC-снимке и одинаково просто реализует оба режима (`rating` и `newest`).
- **Отвергнутая альтернатива — сортировка по рейтингу на стороне SQL (`LEFT JOIN` / коррелированный подзапрос + `ORDER BY rating DESC`):** ломает индексный план `ix_comments_article_id_creation_date_id`, вводит `Using temporary; Using filesort` в MySQL 8 и требует либо отдельного расчёта реакций второй раз, либо усложнения выборки с риском рассинхронизации с `likes_by_id`/`dislikes_by_id`.

## 6. Влияние на клиента и `openapi.json`

- **Категория влияния на `client/`:** `breaking` (меняется порядок комментариев по умолчанию в `GET /articles/{article_id}`: вместо хронологического `creation_date ASC` возвращается сортировка по рейтингу `rating DESC`, а также добавляется опциональный query-параметр `comments_sort=rating|newest`).
- **Изменения в `server/openapi.json`:** у операции `GET /articles/{article_id}` (`articles_item_get`) появляется опциональный query-параметр `comments_sort` (`schema.type: "string"`, `enum: ["rating", "newest"]`, `default: "rating"`). Схема ответа `ArticleItemResponse` не меняется.
- **Что учесть на стороне `client/`:** подключить переключатель сортировки комментариев («По рейтингу» / «По новизне») к `comments_sort=rating|newest` (или использовать новый порядок по умолчанию без доп. клиентской пересортировки).

## 7. Затронутые существующие тесты (`ALLOW_TEST_CHANGES_PATHS`)

Смена дефолтного порядка в `comment.from_article` / `comment.answers` и `GET /articles/{article_id}` на `(rating DESC, creation_date DESC, id DESC)` на каждом уровне с эффективным рейтингом `0` у удалённых заглушек затрагивает существующие тесты порядка в **двух** файлах:

1. `src/db/tests/test_comment.py`:
   - `test_answers_are_nested` (при равных `rating=0` и `creation_date` порядок сиблингов `[4, 2]` вместо `[2, 4]`, tie-breaker `id DESC`);
   - `test_from_article_orders_by_creation_date_then_id` (при равных `rating=0` порядок корней и ответов меняется на `creation_date DESC, id DESC`: `[root_late, root_tie_2, root_tie_1, root_early]` и `[ans_late, ans_tie_2, ans_tie_1, ans_early]`);
   - `test_from_article_enriches_active_comments_and_keeps_deleted_as_stub` (порядок в `root_node["answers"]` меняется с `[reply_id, deleted_id]` на `[deleted_id, reply_id]`, так как `0 > -1`; индекс `guest_answers[0]` сдвигается на `[1]`);
   - `test_from_article_author_preview_active_and_deleted_author` (при равных `rating=0` более поздний `deleted_author_cid` идёт перед `active_cid`).
2. `tests/routes/test_articles_item.py`:
   - `test_articles_item_get_deep_comment_tree` (при равных `rating=0` порядок корней `[created_ids[0], earlier_root_id]`, а внутри `earlier_root`: `[deleted_child.id, sibling_2.id, sibling_1.id]`);
   - `test_articles_item_get_comment_metadata_and_reactions` (порядок `answers_list` у `root_id` меняется с `[reply_id, deleted_id]` на `[deleted_id, reply_id]`, индекс `guest_root["answers"][0]` сдвигается на `[1]`).

При реализации и проверке `make verify` требуется согласованный белый список:
`ALLOW_TEST_CHANGES_PATHS="src/db/tests/test_comment.py tests/routes/test_articles_item.py"`.

Остальные существующие тесты (`test_from_article_uses_constant_query_count`, `test_from_article_deep_branch_no_recursion_error`, `src/tests/test_comment_authors.py`, `src/db/tests/test_reactions.py`, `src/db/tests/test_canonical_reaction_types.py`, `src/db/tests/test_scheme.py` и др.) проверяют одиночные узлы, индексирование по `id`/`text` или SQL-план и не затрагиваются.

## 8. Синхронизация `accepted` ADR

- **`decisions/0016-comments-inline-and-author-bans.md`** — требует обновления при закрытии: отметить реализацию сортировки комментариев по рейтингу и новизне корневого комментария в чеклисте «Что осталось сделать» (выделив в выполненный пункт, оставив инлайн-комментарии, `PATCH /comments/{id}` и баны от автора открытыми).
- **`decisions/0019-accepted-risks-and-open-backlog.md`** — требует обновления при закрытии: добавить в раздел «3. Бэклог открытых вопросов» пункт о возможности отвечать на мягко удалённые комментарии (согласовано на `grill`).
- **`decisions/0009-api-atomicity.md`** — проверен, правки не требуются: `GET /articles/{article_id}` остаётся read-only методом без записей (в таблице методов строка `Все GET | нет | тест не нужен` остаётся актуальной).
- **`decisions/0005-soft-delete.md` и `decisions/0026-unified-reaction-tables.md`** — проверены, инварианты сохраняются без изменений.
