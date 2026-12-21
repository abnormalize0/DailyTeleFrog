---
id: 0164
title: Усилить мягкие ассерты в e2e-тестах чтения профиля, статей и фильтров ленты
areas: [api, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-013]
---

# 0164. Усилить мягкие ассерты в e2e-тестах чтения профиля, статей и фильтров ленты

## Цель

Заменить мягкие проверки (наличие части ключей, голый HTTP `200`, `any(err["pointer"] == ...)`) на точные проверки состава ключей, значений и полного списка `errors` в четырёх e2e-файлах в соответствии с `AGENTS.md` п. 6.

## Проблема

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-013`.

1. `tests/routes/test_users_me.py:33-53` (`test_users_me_get`): запрашивается 7 полей, но `blocked_tags` вообще не проверяется, а для остальных проверяется только `in answer.json()` без значений и без `set(data) == set(requested_data)` — утечка лишнего/приватного поля или пропажа `blocked_tags` пройдёт тест.
2. `tests/routes/test_articles_item.py:62` (`test_articles_item_get`): для гостя выполняется только `assert_ok(...)` (HTTP `200`) без проверки тела и `is_liked is False`/`is_disliked is False`.
3. `tests/routes/test_articles_data.py:75-82` (`test_articles_data_get`): для гостя проверяется только `field in data` без `set(data) == set(request_data)` и без `is_liked is False`/`is_disliked is False` (в отличие от `test_comments_data.py:66-71`).
4. `tests/routes/test_articles_feed.py:110-116, 203-224`: проверяется `any(err["pointer"] == ...)` без проверки точного списка `errors` (`pointer` + `detail`).

## Инварианты

E2e-тесты чтения ресурсов и валидации фильтров сверяют точное множество ключей ответа (исключая лишние/утекшие поля), ожидаемые значения (включая `is_liked is False`/`is_disliked is False` для гостя) и точный список `errors` (`pointer` + `detail`).

## Первопричина

Ранние e2e-тесты создавались как smoke-проверки на наличие ключей и не были подтянуты к стандарту `test_comments_data.py`/`test_comments_item.py`.

## Область изменений

- `tests/routes/test_users_me.py`.
- `tests/routes/test_articles_item.py`.
- `tests/routes/test_articles_data.py`.
- `tests/routes/test_articles_feed.py`.

## Ограничения

- Правка существующих e2e-тестов требует явного согласования `ALLOW_TEST_CHANGES_PATHS`.
- Код приложения не менять (если все ассерты подтверждают действующий контракт).

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-013). `test_users_me_get` проверяет `set(data) == set(requested_data)` (включая `blocked_tags`) и значения всех запрошенных полей; гостевые проверки в `test_articles_item_get` и `test_articles_data_get` проверяют точный набор ключей, ключевые поля статьи и `is_liked is False`, `is_disliked is False`.
- [ ] AC-02 (AUD-20261221-0456784-013). В `test_articles_feed.py:110-116, 203-224` проверки `any(err["pointer"] == ...)` заменены на точное сравнение `errors` (`pointer` и `detail`, через `assert_error(..., errors=...)`).

## Проверочные сценарии

- AC-01. Проверить, что добавление лишнего ключа в ответ `GET /users/me` или возврат `is_liked=True` для гостя в `GET /articles/{id}`/`/data` роняет соответствующие тесты.
- AC-02. Проверить, что изменение `detail` или добавление лишней ошибки валидации в `GET /articles` роняет `test_articles_feed.py`; полный `make test` зелёный.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test`.
