---
id: 0135
title: Убрать неиспользуемые функции чтения метаданных комментария
areas: [db, tests]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-017]
---

# 0135. Убрать неиспользуемые функции чтения метаданных комментария

## Цель

Перенести проверки на действующий путь получения статуса и даты и удалить неиспользуемые функции.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-017.

После #100 `comment.is_deleted` и `comment.creation_date` в `src/db/comment.py` вызываются только тестами. Очистка передавалась в #103, но отсутствовала в согласованном списке символов.

## Инварианты

Чтение статуса и даты сохраняет различие между доступным, удалённым и отсутствующим комментарием после удаления лишних точек входа.

## Первопричина

Объединённое чтение в #100 заменило два вызова. Старые функции остались в unit-тестах и не попали в список #103.

## Область изменений

`src/db/comment.py`, `backend.get_comment_data`, экспорт и динамическая регистрация, `src/db/tests/test_comment.py` и `src/tests/test_query_efficiency.py`. ADR 0005 и 0029.

## Ограничения

Сохранить проверяемое поведение и количество обращений к БД. Исключить посторонние изменения выборок.

## Критерии приёмки

- [x] AC-01 (AUD-017). Обе старые функции и ссылки на них удалены после сверки вызовов. Действующий путь покрывает ранее проверявшиеся состояния.
- [x] AC-02 (AUD-017). Получение статуса с датой не добавляет повторных обращений к comments и articles.

## Проверочные сценарии

- AC-01. Проверить поиск по символам и регистрации. Для корневого комментария и ответа сверить даты. Проверить отсутствующий и мягко удалённый комментарий, а также удаление статьи.
- AC-02. Перехватить SQL реального `get_comment_data` при запросе даты и нескольких полей. Сопоставить результаты с `get_status_and_creation_date` и числом чтений до удаления.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0135-retire-unused-comment-helpers`.
- **Что сделано:**
  - Удалены неиспользуемые функции `is_deleted` и `creation_date` из `src/db/comment.py`.
  - В `src/db/tests/test_comment.py` все проверки переведены на `comment.get_status_and_creation_date` и добавлен тест `test_get_status_and_creation_date_covers_all_states` (активный корень и ответ с точным совпадением дат, мягко удалённый комментарий, отсутствующий id и скрытие после удаления статьи).
  - В `src/tests/test_query_efficiency.py` переведён `test_comment_single_query_existence_reactions_and_date` на `comment.get_status_and_creation_date` и добавлен `test_get_comment_data_matches_status_and_creation_date_without_extra_reads` для сверки `backend.get_comment_data` (только `creation_date` и полный набор полей) с `comment.get_status_and_creation_date` и подсчётом обращений к `comments` и `articles`.
- **Причины и решения** — после #100 `backend.get_comment_data` использует объединённый `comment.get_status_and_creation_date`, поэтому старые функции вызывались только тестами. Перевод тестов на действующий путь и удаление мёртвых функций убрали дублирующие точки входа без изменения SQL-выборок и контракта API.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (AUD-017) | `grep -rnE "comment\.(is_deleted\|creation_date)" src/ tests/ quality/` (нет вызовов удалённых функций), `make verify` (`vulture`, `mypy`, `ruff`, `import-linter` — PASSED), `make test` (`test_comment.py`: переведённые тесты + `test_get_status_and_creation_date_covers_all_states` — PASSED) | PASS |
| AC-02 (AUD-017) | `make test` (`src/tests/test_query_efficiency.py`: `test_comment_single_query_existence_reactions_and_date`, `test_get_comment_data_single_existence_check_and_negative_cases`, `test_get_comment_data_matches_status_and_creation_date_without_extra_reads` — ровно 1 SELECT к `comments` и 1 обращение к `articles` — PASSED) | PASS |

**Проверенные аналогичные места:**
- `src/db/comment.py::get` и `src/db/comment.py::from_article` — различие активного, мягко удалённого и скрытого удалённой статьёй комментария сохраняется в рамках ADR 0005 и 0029.
- `src/db/article.py::creation_date` — активно используется в `backend.get_article_data`, не является неиспользуемым кодом и оставлена без изменений.
