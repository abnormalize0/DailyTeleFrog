---
id: 0137
title: Проверять ответ каждой конкурентной операции Auth
areas: [tests, auth]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-019]
---

# 0137. Проверять ответ каждой конкурентной операции Auth

## Цель

Связать ответы с исходными операциями и устранить ложный успех при перестановке HTTP-кодов.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-019.

`tests/routes/test_concurrency.py:31–66,361–386`. `_send_together` сортирует статусы. Если login вернёт 204, а logout-all вернёт 200, общий набор совпадёт с ожидаемым.

## Инварианты

Результат относится к отправившей запрос операции независимо от порядка завершения потоков.

## Первопричина

Сортировка ответов уничтожает соответствие между индексом операции и её HTTP-кодом.

## Область изменений

`_send_together`, `test_auth_operations_different_users` и остальные вызовы помощника в `tests/routes/test_concurrency.py`. ADR 0012 и 0019.

## Ограничения

Не назначать заранее победителя в гонке одинаковых операций. Не ослаблять проверку исключений и таймаутов.

## Критерии приёмки

- [x] AC-01 (AUD-019). Каждый ответ разнородной группы сверяется с ожидаемым результатом именно своей операции.
- [x] AC-02 (AUD-019). Однородные гонки допускают любого победителя при сохранении проверок числа успехов, отказов и завершения потоков.

## Проверочные сценарии

- AC-01. Для проверяемого сопоставления подать результаты login=204 и logout-all=200. Даже при совпадении отсортированного набора несоответствие должно обнаруживаться. Правильные коды с обратным порядком завершения принимаются.
- AC-02. Прогнать одновременную регистрацию и смену email. Проверить отклонение лишнего успешного ответа, исключение запроса и обработку таймаута.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0137-assert-auth-results-by-operation`.
- **Что сделано** — в `tests/routes/test_concurrency.py::_send_together` убрана сортировка ответов: коды сохраняются в `codes[index]` и возвращаются строго в порядке индексов `0..count-1` с общим бюджетом ожидания `join_timeout_s`; добавлен помощник `_assert_single_winner` для однородных гонок (`test_users_post_same_username`, `test_users_me_email_put_same_email`, `test_users_post_same_email_different_usernames`); `test_auth_operations_different_users` переведён на позиционную сверку без `sorted(...)`; добавлены 4 теста (`test_send_together_preserves_operation_order_and_detects_swapped_codes`, `test_send_together_single_winner_allows_any_winner_and_rejects_extra_success`, `test_send_together_propagates_request_exception`, `test_send_together_fails_on_join_timeout`).
- **Причины и решения** — ранее `_send_together` накапливал коды в общем списке и возвращал `sorted(codes)`, что маскировало перестановку HTTP-кодов между разными операциями (например, `login=204` и `logout-all=200`). Запись результата в предварительно выделенный слот `codes[index]` сохраняет привязку кода к операции независимо от порядка завершения потоков, а явный `_assert_single_winner` сохраняет независимость от победителя для однородных гонок.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `test_auth_operations_different_users` (позиционное сравнение без `sorted(...)` для 8 параллельных операций Auth) и `test_send_together_preserves_operation_order_and_detects_swapped_codes` (обнаружение `login=204` / `logout-all=200` при совпадении отсортированного набора и принятие правильных кодов при обратном порядке завершения) — PASSED в полном `make test` (`716` unit + `149` e2e). | PASS |
| AC-02 | `test_users_post_same_username`, `test_users_me_email_put_same_email`, `test_users_post_same_email_different_usernames` через `_assert_single_winner`, а также `test_send_together_single_winner_allows_any_winner_and_rejects_extra_success` (любой победитель принимается, 2+ успеха или 0 успехов отклоняются), `test_send_together_propagates_request_exception` (`requests.ConnectionError`), `test_send_together_fails_on_join_timeout` (`join_timeout_s=0.1`, `elapsed < 2.0`) — все PASSED в полном `make test`. | PASS |

**Проверенные аналогичные места** — все 4 вызова `_send_together` в `tests/routes/test_concurrency.py` (обновлены); `_run_ordered_race` в `tests/routes/test_concurrency.py` (уже возвращает именованную пару `(first, second)`); `tests/routes/test_reactions_unified.py` (локальный `threading.Barrier`, все операции ожидают единый статус `204`); `src/db/tests/test_reactions.py` (каждый поток сам проверяет `assert not status.is_error`).
