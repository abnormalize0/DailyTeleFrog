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

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-005`.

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

- [ ] AC-01 (AUD-20261221-0456784-005). Обе функции в `src/api/routes/comments_like.py` содержат секции `Принимает`, `Отдает`, `Ошибки`, `Контракт`, точно отражающие ошибки (`401`/`403`/`404`/`422`), идемпотентность и взаимоисключение с дизлайком.

## Проверочные сценарии

- AC-01. AST-проверка всех 37 `api_*` в `src/api/routes/*.py` подтверждает наличие 4 секций (`Принимает`, `Отдает`, `Ошибки`, `Контракт`) у 37 из 37 обработчиков; `make verify` проходит.

## Перед закрытием

Выполнить `make verify`.
