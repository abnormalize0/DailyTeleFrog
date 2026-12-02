---
id: 0080
title: Эскалировать открытые записи db-concurrency из REJECT_LOG.md в детерминированные проверки
areas: [db, auth, tests, quality]
date: 2026-12-02
---

# 0080. Эскалировать открытые записи `db-concurrency` из `REJECT_LOG.md` в детерминированные проверки

## Проблема
В [REJECT_LOG.md](../REJECT_LOG.md) накопились 2 открытые записи класса `db-concurrency` (по правилу журнала 2+ `open`-записи одного класса подлежат эскалации в детерминированную проверку):
1. **Строка 24 (`issue-0009-subscription-blacklist-race`):** пакетные/многополевые параллельные `PATCH /users/me` одного пользователя без пред-блокировки строк `users` в каноническом порядке допускали AB-BA deadlock по `user_relations`/`tag_relations`/`users`, и e2e-тесты не покрывали этот сценарий.
2. **Строка 27 (`issue-0077-expand-e2e-concurrency-and-soft-delete-tests`):** `POST /auth/logout` не блокировал строку пользователя (`lock_user=True`), допуская воскрешение сессии параллельным `POST /auth/refresh`, а тест `test_auth_logout_vs_refresh_same_token` использовал недетерминированный barrier и слабый допуск `in (200, 401)` (через промежуточную переменную `refresh_code = results["refresh"].status_code`, обходившую `quality/weak_test_checks.py`).

## Что нужно сделать
1. Добавить AST-проверку (например, `quality/concurrency_checks.py` + `quality/quality_gate.py`) на обязательный `lock_user=True` и `session.rollback()` при `auth_error` в критичных auth/account-роутах `src/api/routes/`, вызывающих отзыв токенов или смену чувствительных данных (`revoke_all_tokens`, `revoke_refresh_token`, `revoke_access_token`, `backend.logout`, `backend.delete_user`, `backend.change_password`, `backend.change_email`) с `require_auth(session, ...)`.
2. Добавить AST-проверку на обязательный предварительный вызов `rows.lock_user_and_targets(...)` до цикла при пакетном обновлении связей (`user.sub_user` / `user.block_user`) в `src/backend.py`.
3. Усилить `quality/weak_test_checks.py`: отслеживать локальные алиасы `<var> = <expr>.status_code` в пределах функции, чтобы исключить обход запрета `status_code in (...)` через промежуточную переменную (`code = resp.status_code; assert code in (200, 401)`).
4. Покрыть все три проверки позитивными и негативными unit-тестами в `quality/tests/`.
5. Перевести строки 24 и 27 в `REJECT_LOG.md` из `open` в `escalated -> ...`, явно указав, что общий анализ произвольных AB-BA дедлоков и TOCTOU на новых таблицах неформализуем статическим AST и остаётся за `_run_ordered_race` и ревью. (Согласование `ALLOW_PROTECTED_PATHS` для `server/quality/*` и `server/REJECT_LOG.md` получено от пользователя.)

## Готово, когда
- Все 3 AST-проверки и их unit-тесты добавлены и подключены в `quality/quality_gate.py`.
- Строки 24 и 27 в `REJECT_LOG.md` переведены в `escalated -> ...`.
- `make verify` и полный `make test` проходят без ошибок.
