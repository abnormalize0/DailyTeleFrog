---
id: 0136
title: Завершать потоки тестов гонок при ошибке ожидания
areas: [tests, auth]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-018]
---

# 0136. Завершать потоки тестов гонок при ошибке ожидания

## Цель

Гарантировать завершение запущенных запросов до очистки тестового сервера, в том числе при исключениях.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-018.

`tests/routes/test_concurrency.py:232–268`. В `_run_ordered_race` блокировка освобождается в finally, но при исключении управление не доходит до join.

## Инварианты

После выхода из помощника гонки не остаётся запросов, продолжающих работу с фикстурой при её очистке.

## Первопричина

Исключение при ожидании SQL освобождает блокировку в finally, но пропускает следующий за ним join.

## Область изменений

`tests/routes/test_concurrency.py::_run_ordered_race`, ожидание processlist, снятие GET_LOCK и очистка `server`. Проверить вызовы после #122.

## Ограничения

Не заменять синхронизацию задержками, не прятать исходный сбой и не ждать незапущенный поток.

## Критерии приёмки

- [x] AC-01 (AUD-018). При отказе до и после старта второго потока блокировка снята и все запущенные потоки проверены до teardown. Время ожидания ограничено.
- [x] AC-02 (AUD-018). Причина отказа видна в диагностике. Штатный сценарий продолжает доказывать пересечение запросов.

## Проверочные сценарии

- AC-01. В изолированном тесте вызвать отказ ожидания первого, затем второго запроса. Для каждого случая проверить освобождение блокировки и отсутствие живых потоков до остановки сервера.
- AC-02. Запустить штатную пару с контролем ожидания обеих сторон. Для ошибочной пары сверить, что сообщение указывает на исходный этап отказа.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0136-join-race-workers-on-failure`.
- **Что сделано** — в `tests/routes/test_concurrency.py::_run_ordered_race` добавлено отслеживание реально запущенных потоков (`started_threads`), перенесён `join` во внешний `finally` строго после снятия `RELEASE_LOCK` с общим ограниченным бюджетом времени `join_timeout_s`, сохранением исходного исключения (`primary_exc`) и фиксацией незавершившихся потоков через `primary_exc.add_note(...)`; добавлены опциональные keyword-only параметры `wait_timeout_s` и `join_timeout_s` и 3 изолированных e2e-теста (`test_run_ordered_race_joins_first_worker_on_wait_failure`, `test_run_ordered_race_joins_both_workers_on_second_wait_failure`, `test_run_ordered_race_bounds_join_wait_and_preserves_failure`).
- **Причины и решения** — ранее `first_thread.join` / `second_thread.join` располагались после блока `with db_engine.connect()`, поэтому при `pytest.fail` в `_wait_for_processlist` блокировка снималась, но запущенные потоки не дожидались завершения до teardown фикстуры `server`. Вынесение `join` во внешний `finally` после закрытия `gate_conn` и снятия `GET_LOCK` гарантирует завершение только реально запущенных потоков за ограниченное время без подмены исходной ошибки.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `test_run_ordered_race_joins_first_worker_on_wait_failure` (отказ до старта второго потока: `IS_FREE_LOCK == 1`, второй не запускался, первый завершён до возврата), `test_run_ordered_race_joins_both_workers_on_second_wait_failure` (отказ после старта второго: `IS_FREE_LOCK == 1`, оба потока завершены до teardown), `test_run_ordered_race_bounds_join_wait_and_preserves_failure` (ограничение времени `join_timeout_s=0.2`, `elapsed < 2.0`, `IS_FREE_LOCK == 1`) — все PASSED в полном `make test`. | PASS |
| AC-02 | В трёх новых тестах проверено сохранение исходного сообщения (`"Timed out waiting for MySQL state"`, `"Second request finished before waiting on MySQL lock"`) и наличие заметки о зависшем потоке (`race-first`) в `__notes__`; штатные тесты гонок (включая вызовы из #122) без ослабления ожидания обеих сторон — все 145 e2e-тестов PASSED в `make test`. | PASS |

**Проверенные аналогичные места** — `src/api/tests/test_shared.py::test_require_auth_lock_user_rejects_concurrent_revocation` (корректный `finally` + `join` с проверкой `thread.ident is not None`), `tests/routes/test_concurrency.py::_send_together` и `tests/routes/test_reactions_unified.py` (используют `threading.Barrier` без промежуточных ожиданий между `start` и `join`), все 17 вызовов `_run_ordered_race` в `tests/routes/test_concurrency.py` (обратная совместимость сохранена).
