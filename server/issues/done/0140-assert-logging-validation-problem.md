---
id: 0140
title: Проверять Problem Details в тесте логирования ошибки 422
areas: [tests, logging]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-022]
---

# 0140. Проверять Problem Details в тесте логирования ошибки 422

## Цель

Проверять полный контракт ошибки нечислового limit в сценарии логирования.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-022.

В `tests/routes/test_logging.py:149` проверяется только код 422. Даже неверное тело ошибки пройдёт этот assert.

## Инварианты

Сценарий логирования неверного limit подтверждает и запись запроса, и точное соответствие ошибки клиентскому контракту.

## Первопричина

Одиночное сравнение status_code не выявляет неверные тип, содержимое и указатель ошибки.

## Область изменений

`tests/routes/test_logging.py`, `tests/helpers.py::assert_error`, схема `ArticlesGetQuery` и проверки ошибок `GET /articles`. ADR 0011 и 0022.

## Ограничения

Не менять контракт маршрута, тексты ошибок или ограничения логирования ради проверки.

## Критерии приёмки

- [x] AC-01 (AUD-022). Проверены статус, MIME-тип, тип ошибки, detail и указатель поля limit по правилам проекта.
- [x] AC-02 (AUD-022). Утверждения об обрезке query, отсутствии хвоста и регистрации статуса сохранены.

## Проверочные сценарии

- AC-01. Передать `limit=not_an_int`, сверить 422 через `assert_error`. На примере с тем же статусом и неверным указателем убедиться, что проверка выявляет различие.
- AC-02. Сопоставить записи успешного и ошибочного запроса. Проверить маркер за границей обрезки и наличие кода результата.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0140-assert-logging-validation-problem`.
- **Что сделано** — в `tests/routes/test_logging.py` заменена одиночная проверка `err_answer.status_code == 422` в `test_long_query_truncated_and_error_logged` на `assert_error(err_answer, "validation", STRUCTURE_ERROR)` и точное сравнение `errors == [{"pointer": "/limit", "detail": "must be int"}]` при полном сохранении проверок обрезки query, отсутствия хвоста и логирования статуса/метаданных ошибки. Попутно по согласованию усилена аналогичная ручная проверка `422` для `json_exact` в `test_request_size_boundary_and_content_type_priority` (`assert_error(json_exact, "validation", STRUCTURE_ERROR)` и `errors == [{"pointer": "/username", "detail": "must be at most 1024 characters"}]`).
- **Причины и решения** — одиночное сравнение HTTP-кода или неполный набор ручных `assert` пропускает расхождения в `detail`, `title` и массиве `errors`; использование `assert_error` и точного равенства `errors` закрывает полный контракт Problem Details (ADR 0011, 0030) без изменения кода `src/` и контракта API.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `make test` → `tests/routes/test_logging.py::test_long_query_truncated_and_error_logged PASSED` (проверяет 422, `application/problem+json`, `/errors/validation`, `title`, `detail == STRUCTURE_ERROR`, `errors == [{"pointer": "/limit", "detail": "must be int"}]`); отдельная проверка с тем же статусом 422 и `pointer: "/wrong_field"` подтвердила срабатывание `AssertionError` | PASS |
| AC-02 | `make test` → `tests/routes/test_logging.py::test_long_query_truncated_and_error_logged PASSED` (сохранены проверки `"..."`, отсутствия `tail_marker`, `actor`, `422`, `error_type=/errors/validation`, `error_title` и отсутствия `detail` в логе) | PASS |

**Проверенные аналогичные места** — поиск `status_code == 422` по всем `tests/routes/` выявил единственное аналогичное место: `tests/routes/test_logging.py::test_request_size_boundary_and_content_type_priority` (`json_exact`), которое также переведено на `assert_error` + точную проверку `errors` (`/username`); прочие e2e-тесты `tests/routes/` уже используют `assert_error`.
