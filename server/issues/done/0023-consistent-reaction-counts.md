---
id: 0023
title: Считать лайки, дизлайки и рейтинг согласованно без повторных COUNT(*)
areas: [db, articles, comments, tests]
date: 2026-11-23
---

# 0023. Считать лайки, дизлайки и рейтинг согласованно без повторных COUNT(*)

## Проблема
При чтении статьи, её данных, превью и данных комментария счётчики `likes`, `dislikes` и `rating` запрашиваются раздельными `COUNT(*)`, причём `rating` пересчитывает оба счётчика заново. Это удваивает число запросов подсчёта реакций и под уровнем изоляции `READ COMMITTED` допускает противоречивый ответ, где `likes - dislikes != rating`.

## Как возникает и к чему приводит
- *Как возникает:* `backend.get_article`, `backend.get_article_preview`, `backend.get_article_data` и `backend.get_comment_data` вызывают `likes_count`, `dislikes_count` и `rating` по отдельности. Внутри `article.rating` (`src/db/article.py`) и `comment.rating` (`src/db/comment.py`) повторно вызываются `_count_likes` и `_count_dislikes` — итого 4 отдельных `SELECT COUNT(*)` вместо одного. Поскольку сервер работает в режиме `READ COMMITTED` (`src/api/shared.py::get_session`, см. `decisions/0009-api-atomicity.md`), каждый `SELECT` видит свой собственный снимок MVCC.
- *Негативный эффект:*
  - выполняются лишние `COUNT(*)` по таблицам реакций в `GET /articles/{id}`, `GET /articles/{id}/data`, `GET /comments/{id}` и `GET /articles`;
  - если между вызовами `likes_count`/`dislikes_count` и `rating` другой пользователь поставил, снял или переключил реакцию, клиент в одном JSON-ответе получает противоречивые числа (например, `likes: 5, dislikes: 1, rating: 5`, либо при переключении лайка на дизлайк оба счётчика отражают разные моменты времени).

## Желаемое поведение
- Для одиночных чтений (`get_article`, `get_article_data`, `get_comment_data`) счётчики лайков и дизлайков статьи или комментария читаются за один SQL-запрос с двумя скалярными подзапросами `COUNT(*)` (единый MVCC-снимок даже под `READ COMMITTED`), а `rating` всегда вычисляется как `likes - dislikes` из этих же значений без повторных обращений к БД.
- Если в `GET /articles/{id}/data` или `GET /comments/{id}` запрошено только `likes` или только `dislikes`, лишний подзапрос не выполняется; при запросе `rating` или любой комбинации `likes`/`dislikes`/`rating` числа берутся согласованно из одного SQL-запроса.
- В пакетной сборке ленты (см. `issues/0022-avoid-full-row-fetches.md`) `rating` также вычисляется из уже собранных `likes` и `dislikes` без повторных `COUNT(*)`.
- В каждом JSON-ответе гарантируется инвариант `rating == likes - dislikes`; схема и правило `decisions/0002-db-write-pattern-and-indexes.md` (подсчёт на лету без кэша) сохраняются без изменений.

## Готово, когда
- `get_article`, `get_article_preview`, `get_article_data` и `get_comment_data` не выполняют повторных `COUNT(*)` для вычисления `rating`.
- При совместном чтении `likes`/`dislikes`/`rating` данные читаются согласованно в одном SQL-запросе, и в ответе всегда выполняется `rating == likes - dislikes`.
- Добавлены unit-тесты (проверка количества SQL-запросов и согласованности значений), полный `make test` проходит.

## Итог
- **Ветка:** `issue-0023-consistent-reaction-counts`
- **Что сделано:**
  - В `src/db/article.py` и `src/db/comment.py` добавлены `_count_reactions` и `reaction_counts(..., *, check_exists=True)`, читающие `(likes, dislikes)` за один SQL-запрос с двумя скалярными подзапросами `COUNT(*)`; `article.rating` и `comment.rating` переведены на `_count_reactions`; в `comment.likes_count`, `comment.dislikes_count` и `comment.rating` добавлен опциональный флаг `check_exists=True`.
  - В `src/db/article.py::previews_by_ids` раздельные `GROUP BY` по `article_likes` и `article_dislikes` объединены в один запрос `UNION ALL` с вычислением `rating = likes - dislikes`.
  - В `src/backend.py` добавлен хелпер `_reaction_accessors` и обновлены `get_article`, `get_article_data` и `get_comment_data`: при запросе только `likes` или только `dislikes` выполняется одиночный `COUNT(*)`, при запросе `rating` или любой комбинации счётчиков — один общий запрос `reaction_counts` без повторных `COUNT(*)`.
  - Добавлены unit-тесты в `src/tests/test_reaction_counts.py` (число SQL-запросов, все комбинации `requested_data`, негативные кейсы и согласованность при конкурентном переключении реакции под `READ COMMITTED`).
- **Причины и решения:** под `READ COMMITTED` отдельные `SELECT COUNT(*)` видят разные MVCC-снимки, что приводило к 4 запросам и риску расхождения `likes - dislikes != rating`. Выполнение обоих `COUNT(*)` в одном `SELECT` (скалярные подзапросы для одиночного чтения, `UNION ALL` для пакетной сборки превью) гарантирует единый MVCC-снимок и инвариант `rating == likes - dislikes` при сохранении подсчёта на лету без кэша (`decisions/0002`).
