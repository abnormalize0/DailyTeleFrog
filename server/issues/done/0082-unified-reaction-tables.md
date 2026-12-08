---
id: 0082
title: Объединить таблицы реакций в article_reactions и comment_reactions
areas: [db, articles, comments, tests]
date: 2026-12-08
---

# 0082. Объединить таблицы реакций в `article_reactions` и `comment_reactions`

## Задача
Заменить 4 раздельные таблицы реакций (`article_likes`, `article_dislikes`, `comment_likes`, `comment_dislikes`) на 2 единые таблицы `article_reactions` и `comment_reactions` с колонкой `reaction_type` (`like` / `dislike`), `CHECK`-ограничением в MySQL и атомарным `INSERT ... ON DUPLICATE KEY UPDATE` — по полному аналогу `user_relations` и `tag_relations` из `decisions/0021-unified-subscription-blacklist-tables.md`.

## Что известно
- Сейчас реакции хранятся в 4 таблицах (`src/db/scheme/article_like.py`, `article_dislike.py`, `comment_like.py`, `comment_dislike.py`), а `article.like`/`dislike` (`src/db/article.py`) и `comment.like`/`dislike` (`src/db/comment.py`) выполняют `DELETE` из противоположной таблицы + `add_if_missing` в целевую без блокировок под `READ COMMITTED`.
- При параллельных `PUT /like` и `PUT /dislike` одного пользователя оба `DELETE` удаляют 0 строк и оба `INSERT` проходят — пользователь одновременно получает `is_liked: true` и `is_disliked: true`, искажая счётчики и рейтинг.
- В `decisions/0009-api-atomicity.md` заявлено, что баг закрыт через `rows.lock_user_reactions`, но этой функции в `src/db/rows.py` больше нет. При этом `decisions/0019-accepted-risks-and-open-backlog.md` (§1.1) и `ARCH_INVARIANTS.md` опираются на то, что для реакций достаточно `READ COMMITTED` и ограничений схемы MySQL — для раздельных таблиц эта предпосылка ложна.
- В `src/db/comment.py::from_article` счётчики лайков и дизлайков комментариев читаются двумя отдельными `SELECT` (в отличие от `UNION ALL` в `article.previews_by_ids`), поэтому под `READ COMMITTED` они могут читаться из разных MVCC-снимков.
- Переход на единые таблицы также упростит `user.get_rating` (2 подзапроса вместо 4), `article_feed.rating_expression` (1 подзапрос вместо 2) и `comment.from_article` / `article.previews_by_ids` (один `GROUP BY` / условный `SUM` в едином снимке).

## Готово, когда
- Решение оформлено новой записью в `decisions/` (и синхронизированы `decisions/0009-api-atomicity.md` и `decisions/0002-db-write-pattern-and-indexes.md`).
- Модели `ArticleLike`/`ArticleDislike` и `CommentLike`/`CommentDislike` заменены на `ArticleReaction` (`article_reactions`) и `CommentReaction` (`comment_reactions`) с общим `ReactionType`, составными PK `(article_id, username)` / `(comment_id, username)`, `index=True` на `username` и `CheckConstraint`.
- В `src/db/article.py`, `src/db/comment.py`, `src/db/article_feed.py` и `src/db/user.py` переключение реакций выполняется атомарным `INSERT ... ON DUPLICATE KEY UPDATE`, снятие (`remove_like`/`remove_dislike`) удаляет строго свой `reaction_type`, а подсчёты лайков/дизлайков/рейтинга выполняются в едином снимке.
- Добавлены негативные/граничные unit- и e2e-тесты (включая проверку `CHECK` в БД, атомарность и невозможность одновременных лайка и дизлайка); внешний HTTP-контракт API не сломан.
- `make verify` и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0082-unified-reaction-tables`
- **Что сделано:**
  - 4 таблицы реакций (`article_likes`, `article_dislikes`, `comment_likes`, `comment_dislikes`) заменены на 2 единые таблицы `article_reactions` (`ArticleReaction`) и `comment_reactions` (`CommentReaction`) с общим `ReactionType(str, Enum)` в `src/db/scheme/base.py`, составными PK `(article_id, username)` / `(comment_id, username)`, `index=True` на `username` и `CheckConstraint`.
  - В `src/db/article.py` и `src/db/comment.py` переключение реакций переведено на атомарный `INSERT ... ON DUPLICATE KEY UPDATE`, снятие (`remove_like` / `remove_dislike`) удаляет строго свой `reaction_type`, а подсчёты и выборки реакций (`_count_reactions`, `previews_by_ids`, `from_article`) выполняются за один запрос в едином MVCC-снимке.
  - Упрощены агрегаты рейтинга в `src/db/article_feed.py::rating_expression` (1 подзапрос вместо 2) и `src/db/user.py::get_rating` (2 подзапроса с условным `COUNT` вместо 4).
  - Адаптированы 5 согласованных тестов (`test_scheme.py`, `test_article_feed.py`, `test_comment.py`, `test_reaction_counts.py`, `test_atomicity.py`) и добавлены новые unit- и e2e-тесты (`src/db/tests/test_reactions.py`, `tests/routes/test_reactions_unified.py`).
  - Создан ADR `decisions/0026-unified-reaction-tables.md` и синхронизированы `decisions/0009-api-atomicity.md`, `decisions/0002-db-write-pattern-and-indexes.md` и `decisions/0019-accepted-risks-and-open-backlog.md`.
- **Причины и решения:**
  - В раздельных таблицах под `READ COMMITTED` без `FOR UPDATE` на `users` параллельные `PUT /like` и `PUT /dislike` одного пользователя могли проходить одновременно; составной PK и `CHECK` в единых таблицах закрывают гонку на уровне схемы MySQL по шаблону `decisions/0021`.
  - В `user.get_rating` использован `COUNT(CASE ...) - COUNT(CASE ...)` без `COALESCE`, что гарантирует отсутствие `NULL` на пустой выборке и сохраняет совместимость с проверками SQL.
  - Внешний HTTP-контракт API не менялся; локальную БД необходимо пересоздать (миграций пока нет).
