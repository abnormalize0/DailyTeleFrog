---
id: 0045
title: Укрепить тесты конкурентности авторизации и покрыть unit-тестом require_auth(lock_user=True)
areas: [api, auth, tests]
date: 2026-11-27
---

# 0045. Укрепить тесты конкурентности авторизации и покрыть unit-тестом require_auth(lock_user=True)

## Проблема
По итогам задачи [0012](done/0012-auth-revocation-race.md) остались два пробела в тестовом покрытии:
1. В `src/api/tests/test_shared.py` нет unit-теста для `require_auth(session, lock_user=True)`, проверяющего повторный резолв токена под блокировкой `rows.lock_user` при конкурентном отзыве токена в `READ COMMITTED`. Сейчас этот сценарий проверяется только в e2e (`tests/routes/test_concurrency.py::test_logout_all_blocks_delete_user`, `test_logout_all_blocks_change_email`).
2. Ряд новых e2e-тестов гонок в `tests/routes/test_concurrency.py` (`test_auth_refresh_vs_revocation`, `test_auth_login_vs_revocation`, `test_revocation_blocks_auth_refresh`, `test_revocation_blocks_auth_login`, `test_auth_login_by_email_vs_change_email`, `test_logout_all_blocks_delete_user`, `test_logout_all_blocks_change_email`, `test_delete_user_vs_sub_user_no_deadlock_and_no_stale_sub`) используют `time.sleep(0.1–0.35)` для задания порядка входа потоков в транзакцию.
3. Под нагрузкой Docker/MySQL в `tests/routes/test_concurrency.py` наблюдались флейки по клиентскому таймауту `ReadTimeout` (`REQUEST_TIMEOUT_S = 10`), например в `test_sub_user_vs_block_user_concurrent_keeps_single_relation`, `test_sub_tag_vs_block_tag_concurrent_keeps_single_relation`, `test_reciprocal_user_relations_no_deadlock` и `test_users_me_patch_batch_opposite_order_no_deadlock`.

## Как возникает и к чему приводит
- *Как возникает:* при высокой нагрузке на CPU/БД первый поток может не успеть дойти до SQL-блокировки за фиксированные `0.1–0.35` секунды, и второй поток захватит блокировку первым.
- *Негативный эффект:* порядок выполнения потоков инвертируется. В частности, в `test_auth_login_vs_revocation[logout_all]` при старте `logout_all` раньше `login` запрос входа легитимно завершится с `200` и создаст токены уже после отзыва, что приведёт к ложному падению `assert rows["access_tokens"] == []` (флаки под нагрузкой). Отсутствие unit-теста на `require_auth(lock_user=True)` также снижает скорость локализации регрессий в `shared.py`.

## Желаемое поведение
- В `src/api/tests/test_shared.py` есть unit-тест, проверяющий `require_auth(session, lock_user=True)` (в том числе отказ с `401` при конкурентном отзыве токена/удалении аккаунта до снятия блокировки).
- E2e-тесты гонок в `tests/routes/test_concurrency.py` не зависят от `time.sleep` для порядка старта: ожидание входа первого потока в критическую секцию выполняется детерминированно (например, через опрос `performance_schema.data_locks` / `information_schema.processlist` или синхронизацию через триггер/блокировку MySQL).
- Устранены флейки по `ReadTimeout` в `tests/routes/test_concurrency.py` под нагрузкой Docker/MySQL (например, достаточный таймаут ожидания конкурентных запросов и корректный проброс исключений потоков).

## Готово, когда
- Добавлены unit-тесты на `require_auth(session, lock_user=True)` в `src/api/tests/test_shared.py`.
- Тесты гонок авторизации в `tests/routes/test_concurrency.py` переведены с `time.sleep` на детерминированную синхронизацию порядка потоков, а таймауты конкурентных запросов не вызывают флейков `ReadTimeout`.
- Полный `make test` проходит стабильно.

## Итог
- **Ветка:** `issue-0045-auth-concurrency-tests-hardening`
- **Что сделано:**
  - В `src/api/tests/test_shared.py` добавлены unit-тесты `test_require_auth_lock_user_holds_row_lock` и `test_require_auth_lock_user_rejects_concurrent_revocation[revoke_tokens|delete_user]` на настоящей MySQL в `READ COMMITTED` с детерминированным ожиданием блокировки через `information_schema.processlist` (`_wait_for_lock_wait`).
  - В `tests/routes/test_concurrency.py` введён `CONCURRENCY_REQUEST_TIMEOUT_S = max(REQUEST_TIMEOUT_S, 30)`, добавлен проброс исключений из рабочих потоков в `_send_together`, `_run_barrier_requests` и `_run_ordered_race`, а 8 упорядоченных тестов гонок переведены с `time.sleep` и `SLEEP(...)` на детерминированный механизм ворот через MySQL `GET_LOCK`/`RELEASE_LOCK` в триггере и ожидание состояния потоков в `information_schema.processlist` (`_wait_for_processlist`).
  - В `test_auth_refresh_vs_revocation` и `test_auth_login_vs_revocation` проверка ответа первого потока усилена с `in (200, 401)` до строгого `== 200`.
- **Причины и решения:**
  - У тестового пользователя `MYSQL_USER` в `db-test` отсутствуют привилегии на `performance_schema.data_locks` (`1142`) и `information_schema.innodb_trx` (`1227`), но `information_schema.processlist` и `GET_LOCK`/`RELEASE_LOCK` доступны без дополнительных прав и позволяют точно отслеживать вход в триггер (`STATE = 'User lock'`) и ожидание строковой блокировки (`FOR UPDATE` или `FOR SHARE` — для `user.authenticate(..., for_update=False)` и целевых пользователей в `rows.lock_user_and_targets`).
  - `_wait_for_processlist` возвращает `bool` (`False` при срабатывании `stop_when`), и `_run_ordered_race` явно падает, если первый поток завершился до входа в триггер, исключая ложноположительный последовательный прогон.
