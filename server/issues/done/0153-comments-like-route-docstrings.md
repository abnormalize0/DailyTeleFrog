---
id: 0153
title: Дополнить докстринги api_comments_like_put и api_comments_like_delete по ADR 0004
areas: [api, docs]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-005]
---

# 0153. Дополнить докстринги `api_comments_like_put` и `api_comments_like_delete` по ADR `0004`

## Цель

Привести докстринги двух оставшихся маршрутов в `src/api/routes/comments_like.py` к обязательному формату ADR `0004` (секции `Принимает`, `Отдает`, `Ошибки`, `Контракт`).

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-005`.

`src/api/routes/comments_like.py:46-54, 77-85`. Функции `api_comments_like_put` и `api_comments_like_delete` — единственные 2 из 37 обработчиков `api_*`, в докстрингах которых отсутствуют обязательные по `decisions/0004-rest-api.md` (п. 3) секции `Принимает`, `Отдает`, `Ошибки`, `Контракт` (в парном `src/api/routes/comments_dislike.py` все 4 секции присутствуют).

## Инварианты

Все 37 обработчиков `api_*` в `src/api/routes/*.py` документируют `Принимает`, `Отдает`, `Ошибки`, `Контракт` согласованно с `RouteContract` и поведением кода.

## Первопричина

Сокращённые докстринги `Args:`/`Returns:` остались после раннего рефакторинга файла `comments_like.py`.

## Область изменений

- `src/api/routes/comments_like.py` (докстринги `api_comments_like_put` и `api_comments_like_delete`).
- Сверка с `src/api/routes/comments_dislike.py` и `register_contract(...)`.

## Ограничения

Изменять только докстринги в `src/api/routes/comments_like.py`; логику маршрутов, контракты и `openapi.json` не трогать.

## Критерии приёмки

- [x] AC-01 (AUD-20261221-0456784-005). Обе функции в `src/api/routes/comments_like.py` содержат секции `Принимает`, `Отдает`, `Ошибки`, `Контракт`, точно отражающие ошибки (`401`/`403`/`404`/`422`), идемпотентность и взаимоисключение с дизлайком.

## Проверочные сценарии

- AC-01. AST-проверка всех 37 `api_*` в `src/api/routes/*.py` подтверждает наличие 4 секций (`Принимает`, `Отдает`, `Ошибки`, `Контракт`) у 37 из 37 обработчиков; `make verify` проходит.

## Перед закрытием

Выполнить `make verify`.

## Итог

- **Ветка:** `issue-0153-comments-like-route-docstrings`
- **Что сделано:**
  - Дополнены докстринги `api_comments_like_put` и `api_comments_like_delete` в `src/api/routes/comments_like.py` обязательными по ADR `0004` секциями `Принимает`, `Отдает`, `Ошибки`, `Контракт`.
  - В обеих функциях зафиксированы `422 /errors/validation`, `401 /errors/invalid-token`, `404 /errors/not-found` (включая удалённый комментарий или удалённую статью), идемпотентность и невлияние `DELETE` на дизлайк; в `api_comments_like_put` также отражены `403 /errors/forbidden` (автор комментария) и автоматическое снятие дизлайка.
- **Причины и решения:**
  - Сокращённые докстринги `Args:`/`Returns:` остались в `comments_like.py` после раннего рефакторинга.
  - Оформление и формулировки выровнены по парному `src/api/routes/comments_dislike.py` и `src/api/routes/articles_like.py`, а также сверены с `register_contract(...)` и фактической реализацией `comment.like`/`comment.remove_like` в `src/db/comment.py` и `require_no_params()` в `src/api/validation.py`. Логика маршрутов, контракты и `openapi.json` не менялись.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | AST-проверка всех `api_*` в `src/api/routes/*.py`: 37/37 обработчиков содержат секции `Принимает`, `Отдает`, `Ошибки`, `Контракт` (`Missing sections (0)`); `make verify` — `GUARD PASSED`, 77 passed, `QUALITY GATE PASSED`; `make test` — 896 unit + 157 e2e passed | PASS |

**Проверенные аналогичные места:**
- Все 25 модулей в `src/api/routes/*.py` (37 обработчиков `api_*`): проверены AST-скриптом на наличие всех 4 секций ADR `0004` — пробелов больше нет (37/37).
- Парные маршруты реакций (`src/api/routes/comments_dislike.py`, `src/api/routes/articles_like.py`, `src/api/routes/articles_dislike.py`): сверены вручную — все 4 секции присутствуют и согласованы с `RouteContract`.
