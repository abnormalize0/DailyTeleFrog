---
id: 0110
title: Читать взаимоисключающие флаги реакций и связей за один SELECT-снимок
areas: [db, articles, comments, users, feeds, tests]
date: 2026-12-14
---

# 0110. Читать взаимоисключающие флаги реакций и связей за один `SELECT`-снимок

## Задача
Устранить чтение взаимоисключающих состояний `(is_liked, is_disliked)` и `(sub_*, blocked_*)` из разных MVCC-снимков под `READ COMMITTED`, сократив вдвое число `SELECT` к единым таблицам `article_reactions`, `comment_reactions`, `user_relations` и `tag_relations` (по аналогии с уже внедрённым единым чтением в `comment.get`, `comment.from_article`, `article.previews_by_ids` и `reaction_counts`).

## Что известно
- **Реакции `(is_liked, is_disliked)`:**
  - `src/backend.py:122-127` (`get_article`), `src/backend.py:525-530` (`get_article_data`), `src/backend.py:466-471` (`get_comment_data`) вызывают отдельно `is_liked` и `is_disliked` (`src/db/article.py:186-257`, `src/db/comment.py:849-920`) — два отдельных PK-запроса к одной строке `(article_id/comment_id, username)`.
  - При параллельном переключении `like ↔ dislike` под `READ COMMITTED` между двумя `SELECT` один HTTP-ответ может вернуть противоречивые `{"is_liked": true, "is_disliked": true}` (нарушение инварианта `decisions/0026-unified-reaction-tables.md`).
- **Связи профиля `(sub_users, blocked_users)` и `(sub_tags, blocked_tags)`:**
  - `src/backend.py:564-571` (`get_user_data`) при запросе пары `sub_users` + `blocked_users` (или `sub_tags` + `blocked_tags`) делает 2 отдельных `SELECT` к `user_relations` (и 2 к `tag_relations`) на разных снимках (`src/db/user.py:1036-1143`). При переключении подписки/блокировки один пользователь или тег может попасть сразу в оба списка одного ответа (нарушение `decisions/0021-unified-subscription-blacklist-tables.md`).
- **Связи в ленте (`article_feed.py`):**
  - `src/db/article_feed.py:161-180` (`apply_exclude_filters`) и `:262-279` (`apply_subscription_filter`) при `include_nonsub=False` опрашивают `user_relations` и `tag_relations` по два раза (4 `SELECT` на 2 таблицы на разных снимках).
- Блокировки не требуются (`decisions/0019` §1.1): достаточно парных хелперов, читающих `reaction_type` / `(target, relation_type)` одним `SELECT` (если запрошены оба поля из пары; при запросе одного поля сохраняется минимальный запрос).

## Готово, когда
- В `src/db/article.py` и `src/db/comment.py` добавлено чтение `(is_liked, is_disliked)` одним `SELECT reaction_type` (использовано в `backend.get_article`, а в `backend.get_article_data` / `backend.get_comment_data` — когда запрошены оба поля).
- В `src/db/user.py` добавлено парное чтение `user_relations` и `tag_relations` одним `SELECT` (использовано в `backend.get_user_data` при запросе обеих сторон пары и в `src/db/article_feed.py` при `include_nonsub=False`, чтобы `user_relations` и `tag_relations` читались не более 1 раза за запрос ленты).
- Добавлены unit-тесты на согласованность и число SQL-запросов (в `src/tests/test_query_efficiency.py` / `src/tests/test_reaction_counts.py` / `src/db/tests/`).
- `make verify` и полный `make test` проходят.
