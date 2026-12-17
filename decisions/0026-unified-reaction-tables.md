---
id: 0026
title: Единые таблицы реакций article_reactions и comment_reactions вместо раздельных таблиц лайков и дизлайков
status: accepted
implementation: done
scope: [backend]
areas: [db, articles, comments]
files: [server/src/db/scheme/base.py, server/src/db/scheme/article_reaction.py, server/src/db/scheme/comment_reaction.py, server/src/db/scheme/__init__.py, server/src/db/article.py, server/src/db/comment.py, server/src/db/article_feed.py, server/src/db/user.py, server/src/db/tests/test_reactions.py, server/src/db/tests/test_canonical_reaction_types.py, server/tests/routes/test_reactions_unified.py]
date: 2026-12-08
updated: 2026-12-17
superseded_by:
supersedes:
---

# 0026. Единые таблицы реакций `article_reactions` и `comment_reactions`

## Правило для агента
- Взаимоисключающие реакции пользователей на статьи и комментарии (лайк и дизлайк) хранятся в единых таблицах `article_reactions` и `comment_reactions` с колонкой `reaction_type` (`String(16, collation="utf8mb4_0900_bin")`, `ReactionType.LIKE` / `ReactionType.DISLIKE`) и `CHECK`-ограничением в MySQL.
- Бинарное `NO PAD` сравнение `utf8mb4_0900_bin` задаётся только на колонке `reaction_type` (глобальный collation `utf8mb4_0900_ai_ci` для имён и тегов не меняется), чтобы `CHECK` отклонял неканонические варианты регистра, диакритики и хвостовых пробелов.
- Установка и переключение реакции выполняются одним атомарным `INSERT ... ON DUPLICATE KEY UPDATE reaction_type = ...` (`_set_reaction` в `src/db/article.py` и `src/db/comment.py`), без раздельных таблиц и без блокировки строк `users`.
- Снятие реакции (`remove_like` / `remove_dislike`) удаляет строго свой `reaction_type`, а подсчёты `likes` / `dislikes` / `rating` и вычисление флагов `is_liked` / `is_disliked` выполняются в SQL в одном запросе (единый MVCC-снимок под `READ COMMITTED`, без регистрозависимого ветвления по строкам в Python).

## Контекст
Задача `server/issues/done/0082-unified-reaction-tables.md`. Ранее реакции хранились в четырёх отдельных таблицах (`article_likes`, `article_dislikes`, `comment_likes`, `comment_dislikes`). После снятия контентных блокировок `rows.lock_user_reactions` (см. [0019](0019-accepted-risks-and-open-backlog.md), §1.1) при параллельных `PUT /like` и `PUT /dislike` одного пользователя под `READ COMMITTED` оба `DELETE` из противоположных таблиц видели 0 строк и оба `INSERT` проходили — пользователь одновременно получал `is_liked: true` и `is_disliked: true`. Кроме того, `comment.from_article` читал счётчики лайков и дизлайков двумя отдельными `SELECT`, что допускало рассинхронизацию MVCC-снимков.

В [0021](0021-unified-subscription-blacklist-tables.md) аналогичная проблема для подписок и блокировок уже решена объединением в `user_relations` и `tag_relations`.

## Решение
1. Заменить 4 таблицы на 2:
   - `article_reactions` (`src/db/scheme/article_reaction.py`): составной PK `(article_id, username)`, `index=True` на `username`, `reaction_type: String(16, collation="utf8mb4_0900_bin")` с `CheckConstraint` (`ck_article_reactions_type`) по `ReactionType`.
   - `comment_reactions` (`src/db/scheme/comment_reaction.py`): составной PK `(comment_id, username)`, `index=True` на `username`, `reaction_type: String(16, collation="utf8mb4_0900_bin")` с `CheckConstraint` (`ck_comment_reactions_type`) по `ReactionType`.
2. Общий `ReactionType(str, Enum)` (`LIKE = "like"`, `DISLIKE = "dislike"`) объявлен в `src/db/scheme/base.py`.
3. В `src/db/article.py` и `src/db/comment.py`:
   - `like` и `dislike` используют атомарный `INSERT ... ON DUPLICATE KEY UPDATE`;
   - `remove_like` и `remove_dislike` фильтруют удаление по `reaction_type`, чтобы снятие лайка не удаляло дизлайк и наоборот;
   - `_count_reactions` использует одиночный `SELECT` с условным `COUNT(CASE ...)`;
   - `article.previews_by_ids` и `comment.from_article` собирают счётчики одним `SELECT ... GROUP BY <entity_id>` с условным `COUNT(CASE ...)` и флаги реакций пользователя одним `SELECT` со сравнением `reaction_type` в SQL (аналогично `user_reaction`).
4. В `src/db/article_feed.py::rating_expression` рейтинг считается одним скалярным подзапросом `COALESCE(SUM(CASE ...), 0)` вместо двух.
5. В `src/db/user.py::get_rating` рейтинг автора считается двумя скалярными подзапросами (`article_reactions` и `comment_reactions`) вместо четырёх.

## Почему
- **Гарантия на уровне БД:** составной PK `(article_id, username)` / `(comment_id, username)` и `CHECK` делают одновременные лайк и дизлайк физически невозможными под любым уровнем изоляции без `FOR UPDATE` на `users`.
- **Единый MVCC-снимок и меньше запросов:** `comment.from_article`, `article.previews_by_ids`, `article_feed.rating_expression` и `user.get_rating` выполняют меньше подзапросов и всегда читают согласованные лайки, дизлайки и рейтинг.
- **Единообразие с [0021](0021-unified-subscription-blacklist-tables.md):** все взаимоисключающие контентные связи в проекте устроены по одному шаблону.

## Варианты

### Вариант A (выбран) — объединить в 2 таблицы с `reaction_type`
- Плюсы: инвариант гарантирован PK и `CHECK` в MySQL, нет блокировок на `users`, упрощаются все агрегаты и чтения.
- Минусы: разрушающее изменение схемы БД (локальную БД нужно пересоздать).

### Вариант B — вернуть `rows.lock_user_reactions` (`FOR UPDATE` на `users`)
- Плюсы: схема БД не меняется.
- Минусы: противоречит [0019](0019-accepted-risks-and-open-backlog.md) (§1.1), создаёт конкуренцию за горячую строку `users` с контуром Auth и не гарантирует инвариант на уровне схемы БД.
- Почему не выбран: уступает варианту A и по надёжности, и по простоте.

## Последствия
- Внешний HTTP-контракт API и OpenAPI не меняются — изменений на клиенте не требуется.
- Локальную БД разработчика необходимо пересоздать (миграций пока нет). При обновлении существующей БД на месте (`ALTER TABLE ... MODIFY COLUMN reaction_type VARCHAR(16) COLLATE utf8mb4_0900_bin NOT NULL`) предварительно нужно нормализовать возможные неканонические значения (`UPDATE ... SET reaction_type = 'like' WHERE reaction_type = 'like'`, аналогично для `'dislike'`), иначе существующая неканоническая строка нарушит `CHECK`. До выполнения `ALTER TABLE` все читатели уже согласованно интерпретируют существующие строки на стороне SQL.
- В `decisions/0009-api-atomicity.md`, `decisions/0002-db-write-pattern-and-indexes.md` и `decisions/0019-accepted-risks-and-open-backlog.md` ссылки на раздельные таблицы реакций актуализированы.

## Условия пересмотра
- Если появятся реакции с дополнительными атрибутами или не взаимоисключающие реакции (например, несколько разных эмодзи от одного пользователя на один пост), потребуется пересмотр первичного ключа или отдельная таблица.
