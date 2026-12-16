---
id: 0126
title: Читать взаимоисключающие реакции и связи согласованно
areas: [api, db, tests]
date: 2026-12-15
priority: P1
audit: "0120"
findings: [AUD-004, AUD-005]
---

# 0126. Читать взаимоисключающие реакции и связи согласованно

## Цель

Возвращать обе стороны одной реакции или связи из одного снимка при READ COMMITTED.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P1 · AUD-004, AUD-005.

`src/backend.py:122–127,466–471,525–530,564–569` читает стороны пар раздельно. При переключении между запросами получены два истинных флага и одна цель сразу в подписках и блокировках. #82 исключает двойную запись на уровне БД, тест конкурентных PUT читает после их завершения.

## Инварианты

Для одной сущности и одного читателя персональные флаги реакции исключают друг друга. Одна цель не может одновременно присутствовать в обеих коллекциях связей одного ответа.

## Первопричина

Уникальный ключ защищает запись. Под READ COMMITTED два последовательных чтения противоположных состояний могут видеть разные зафиксированные версии одной строки.

## Область изменений

`get_article`, `get_article_data`, `get_comment_data`, `get_user_data` в `src/backend.py`. Проверить также `article.previews_by_ids`, `comment.get`, `comment.from_article` и фильтры ленты. ADR 0021 и 0026.

## Ограничения

Сохранить выбор запрошенных полей и минимальное чтение для одиночного поля. Не менять изоляцию и не вводить общие блокировки контента вопреки ADR 0019.

## Контракт API

Сохранить состав и типы полей `GET /articles/{id}`, `GET /articles/{id}/data`, `GET /comments/{id}/data` и `GET /users/me`, включая правила доступа гостя.

## Критерии приёмки

- [x] AC-01 (AUD-004). Для каждой пары флагов статья и комментарий используют одно чтение типа реакции. Ни одна проекция не выдаёт два истинных флага.
- [x] AC-02 (AUD-005). Для каждой пары списков пользователей или тегов достаточно одного запроса на вид связи. Списки не пересекаются даже при переключении.

## Проверочные сценарии

- AC-01. Сменить like на dislike и обратно во второй транзакции во время чтения. Для полной статьи и обеих `/data` проверить результат и SQL. Проверить отсутствие реакции, одиночный флаг и гостя без чтения персональной реакции.
- AC-02. При чтении `/users/me` переключить подписку и блокировку в обоих направлениях для пользователя и тега. Сверить непересечение, пустой случай, запрос одного списка и число обращений к таблице.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0126-consistent-reaction-relation-reads`.
- **Что сделано** — добавлены однократные чтения пар взаимоисключающих реакций (`article.user_reaction`, `comment.user_reaction`) и связей (`user.get_user_relations`, `user.get_tag_relations` через `_get_relation_pair`); в `src/backend.py` добавлен `_pair_accessors` и переведены `get_article`, `get_article_data`, `get_comment_data`, `get_user_data` на одиночный `SELECT` при запросе обеих сторон пары с сохранением минимального одиночного чтения при запросе одного поля и 0 запросов для гостя; в `comment.get` переиспользован `comment.user_reaction`; в `article.feed_get` и `article_feed.py` при `include_nonsub=False` подписки и чёрные списки читаются по одному запросу на таблицу связей; добавлены unit-тесты `src/tests/test_consistent_reads.py`.
- **Причины и решения** — под `READ COMMITTED` два последовательных `SELECT` по противоположным значениям `reaction_type`/`relation_type` могли видеть разные зафиксированные версии строки при конкурентном переключении. Одиночный `SELECT` по единой таблице (`article_reactions`, `comment_reactions`, `user_relations`, `tag_relations`) даёт единый MVCC-снимок без смены уровня изоляции и без блокировок (согласно ADR 0019, 0021, 0026).

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (AUD-004) | `src/tests/test_consistent_reads.py`: `test_get_article_reads_user_reaction_in_single_snapshot[like/dislike]`, `test_get_article_data_reads_reaction_flags_in_single_snapshot[like/dislike]`, `test_get_comment_data_reads_reaction_flags_in_single_snapshot[like/dislike]`, `test_reaction_reads_no_reaction_single_flag_and_guest`, `test_analogous_projections_read_user_reactions_in_single_snapshot[like/dislike]` — 1 `SELECT` на пару флагов, непересечение при переключении под `READ COMMITTED`, фильтр `reaction_type` для одиночного флага, 0 запросов для гостя (`make test`: 686 unit + 140 e2e passed) | PASS |
| AC-02 (AUD-005) | `src/tests/test_consistent_reads.py`: `test_get_user_data_reads_user_relations_in_single_snapshot[sub/block]`, `test_get_user_data_reads_tag_relations_in_single_snapshot[sub/block]`, `test_user_relations_empty_single_list_and_unknown_user`, `test_feed_get_reads_relations_once_when_include_nonsub_false` — 1 `SELECT` на таблицу связей, непересечение списков при переключении в обоих направлениях, пустые списки, одиночный список с фильтром `relation_type`, 404 без запросов к связям (`make test`: 686 unit + 140 e2e passed) | PASS |

**Проверенные аналогичные места:**
- `article.previews_by_ids` (`src/db/article.py`) — уже выполнял 1 `SELECT` `(article_id, reaction_type)` и 0 для гостя; покрыт тестом переключения под `READ COMMITTED`.
- `comment.from_article` (`src/db/comment.py`) — уже выполнял 1 `SELECT` `(comment_id, reaction_type)` и 0 для гостя; покрыт тестом переключения под `READ COMMITTED`.
- `comment.get` (`src/db/comment.py`) — переведён на общий `comment.user_reaction(..., check_exists=False)` (1 `SELECT`, 0 для гостя); покрыт тестом переключения под `READ COMMITTED`.
- Фильтры ленты (`article.feed_get` / `article_feed.py`) — при `include_nonsub=False` устранено двойное чтение `user_relations` и `tag_relations` (переведено на `user.get_user_relations` / `user.get_tag_relations`, 1 `SELECT` на таблицу); при `include_nonsub=True` сохранено минимальное чтение только `blacklist`.
