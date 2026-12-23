---
id: 0162
title: Синхронизировать докстринги backend и убрать недостижимые проверки status.is_error
areas: [api, backend, docs]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-011]
---

# 0162. Синхронизировать докстринги `backend` и убрать недостижимые проверки `status.is_error`

## Цель

Устранить расхождение докстрингов возвращаемых ошибок в `src/backend.py` (`delete_user`, `change_password`) и очистить подтверждённый кластер недостижимых проверок `status.is_error` / дубль проверки в `src/api/errors.py:68-69`.

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-011`.

1. Докстринги `backend.delete_user` (`src/backend.py:253`) и `backend.change_password` (`src/backend.py:419`) ошибочно утверждают возврат `NotFound — пользователь не найден`, тогда как реально `user.check_password` возвращает `(Status.ok(), False)` и наружу уходит `Forbidden ("Incorrect password")` (как уже корректно задокументировано в `backend.change_email:390`).
2. `src/api/errors.py:68-69` (`problem_response`) повторно проверяет `if status.error_type is None:` сразу после вызова `problem_details(status)` (`errors.py:45-46`), который уже поднимает идентичный `ValueError`.
3. Подтверждены недостижимые ветви `if status.is_error:` / `if feed is None:` для функций, всегда возвращающих успех: `src/api/routes/articles.py:255-259` (`backend.feed_get`), `src/backend.py:257-258, 291-292, 395-396, 423-424` (`user.authenticate`/`user.check_password`), `src/backend.py:116-117, 124-125, 130-131` (`article.reaction_counts`/`user_reaction`/`comment.from_article` с `check_exists=False`).

## Инварианты

- Внутренние докстринги всех функций `src/backend.py` точно совпадают с реально возвращаемыми `ErrorType`.
- Удаление недостижимых веток и дублирующих проверок не меняет внешний HTTP-контракт, обработку реальных ошибок БД и поведение существующих unit-тестов.

## Первопричина

Последовательное упрощение внутренних функций `db` (возврат `Status.ok()` с `None`/`False` для timing-safe аутентификации и `check_exists=False`) без синхронизации вызывающего кода и докстрингов.

## Область изменений

- `src/backend.py` (докстринги `delete_user`, `change_password` и упрощение недостижимых веток `status.is_error`, не ломая публичные сигнатуры, вызываемые тестами).
- `src/api/routes/articles.py` (`api_articles_get`).
- `src/api/errors.py` (`problem_response`).
- Проверить вызывающие места в `src/db/user.py`, `src/db/article.py`, `src/db/comment.py` и `src/tests/`.

## Ограничения

- Не ломать прямые вызовы функций `src/db/` и `src/backend.py` в существующих unit-тестах (сохранить совместимые возвращаемые типы или, если меняется сигнатура, делать это только для функций без зависимости старых тестов).
- Сохранить единую проверку `error_type is None` в `problem_details` (`src/api/errors.py:45-46`) и явный тип для `mypy --strict`.

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-011). Докстринги `backend.delete_user` и `backend.change_password` точно отражают возврат `Forbidden` (в том числе при отсутствующем/удалённом пользователе) и не обещают недостижимый `NotFound`.
- [ ] AC-02 (AUD-20261221-0456784-011). В `src/api/errors.py::problem_response` убрана дублирующая проверка `status.error_type is None`, а в `src/api/routes/articles.py` и `src/backend.py` устранены недостижимые ветви `status.is_error` / `feed is None` без изменения существующих тестов.

## Проверочные сценарии

- AC-01. Сверка докстрингов всех публичных функций `src/backend.py` с реальными ветками `return Status.error(...)`.
- AC-02. Прогон `make verify` (`mypy --strict`, `vulture`) и полного `make test` (все unit- и e2e-тесты зелёные без правок старых тестов).

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Статус** — Отменена (`WontFix`) по решению пользователя (`2026-12-23`, ветка `issue-0158-wire-os-image-build-arg`).
- **Что сделано** — задача снята с `issues/ROADMAP.md` и перенесена в `issues/done/` без реализации.
