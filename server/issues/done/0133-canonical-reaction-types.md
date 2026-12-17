---
id: 0133
title: Обеспечить канонические значения типов реакций в MySQL
areas: [db, tests]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-015]
---

# 0133. Обеспечить канонические значения типов реакций в MySQL

## Цель

Согласовать ограничения хранения реакций с интерпретацией значений в Python.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-015.

`src/db/scheme/article_reaction.py`, `comment_reaction.py`. При `utf8mb4_0900_ai_ci` запись `LIKE` проходит CHECK. В `src/db/article.py:854,891` и `src/db/comment.py:545,569,656` сравнение со строчным значением чувствительно к регистру.

## Инварианты

Строка, которую принимает БД, однозначно интерпретируется как одна и та же реакция во всех SQL-агрегатах и Python-проекциях.

## Первопричина

CHECK наследует сравнение MySQL без учёта регистра и диакритики. Python сравнивает полученные строки с точными значениями перечисления.

## Область изменений

Обе модели реакций `src/db/scheme/`, `ReactionType`, счётчики в `article.py` и `comment.py`, `previews_by_ids`, `from_article`, `comment.get`. ADR 0026.

## Ограничения

Не менять глобальные правила сравнения имён и тегов. Сохранить канонические значения API и составные ключи.

## Критерии приёмки

- [x] AC-01 (AUD-015). Обе таблицы исключают сохранение значений, которые разные читатели интерпретируют неодинаково. Канонические like и dislike поддерживаются.
- [x] AC-02 (AUD-015). Счётчики и персональные флаги совпадают в отдельной и пакетной выдаче. Описано влияние на существующую схему и данные.

## Проверочные сценарии

- AC-01. Прямой записью в MySQL проверить варианты регистра, диакритики и неизвестное значение для статьи и комментария. После отказа проверить отсутствие ошибочной строки.
- AC-02. Записать обе штатные реакции по очереди и сопоставить SQL-подсчёты с данными ленты, статьи и дерева комментариев. Проверить поведение на существующей неканонической записи в изолированной схеме.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0133-canonical-reaction-types`.
- **Что сделано** — на колонке `reaction_type` в `src/db/scheme/article_reaction.py` и `src/db/scheme/comment_reaction.py` задана локальная бинарная `NO PAD` collation `utf8mb4_0900_bin`; в `src/db/article.py` (`user_reaction`, `previews_by_ids`) и `src/db/comment.py` (`from_article`, `user_reaction`) классификация и подсчёт `reaction_type` перенесены в SQL (`COUNT(CASE WHEN ...)` и SQL-предикаты без ветвления по строкам в Python); добавлены тесты `src/db/tests/test_canonical_reaction_types.py`; обновлён `decisions/0026-unified-reaction-tables.md` с описанием влияния на существующую схему и данные.
- **Причины и решения** — по умолчанию колонки наследовали `utf8mb4_0900_ai_ci`, из-за чего MySQL `CHECK` пропускал неканонические варианты регистра и диакритики (`'LIKE'`, `'lïke'`), а Python-сравнение в `previews_by_ids`/`from_article`/`user_reaction` расходилось с SQL-агрегатами. Локальная `utf8mb4_0900_bin` на `reaction_type` закрывает запись неканонических значений на уровне MySQL без изменения collation имён и тегов, а перенос сравнений в SQL гарантирует согласованность всех читателей даже на унаследованной CI-схеме до её пересоздания или `ALTER TABLE`.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `src/db/tests/test_canonical_reaction_types.py::test_reaction_type_rejects_noncanonical_values_in_mysql` (11 вариантов регистра/диакритики/пробелов/неизвестных строк отклоняются в обеих таблицах, `COUNT(*) == 0`) и `test_reaction_type_accepts_canonical_values_in_mysql` (`'like'` и `'dislike'` принимаются) — PASSED в `make test` | PASS |
| AC-02 | `src/db/tests/test_canonical_reaction_types.py::test_canonical_reactions_consistent_across_single_and_batch_reads` и `test_legacy_ci_noncanonical_reaction_row_consistent_across_readers` — PASSED в `make test`; влияние на схему и данные зафиксировано в `decisions/0026-unified-reaction-tables.md` | PASS |

**Проверенные аналогичные места** — `src/db/article.py` (`is_liked`, `is_disliked`, `_count_likes`, `_count_dislikes`, `_count_reactions`, `_remove_reaction`), `src/db/comment.py` (`is_liked`, `is_disliked`, `_count_likes`, `_count_dislikes`, `_count_reactions`, `_remove_reaction`), `src/db/article_feed.py::rating_expression`, `src/db/user.py::get_rating` уже выполняют сравнение `reaction_type` на стороне SQL. Вне области тикета: `user_relations` / `tag_relations` (`RelationType` и `src/db/user.py::_get_relations_pair`) используют аналогичный паттерн `String(16)` + `CHECK` с `utf8mb4_0900_ai_ci` — оставлены без изменений согласно границам задачи.
