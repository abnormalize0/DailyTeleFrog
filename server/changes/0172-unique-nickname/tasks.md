# Tasks: 0172. Уникальность `nickname`, вечное закрепление и ограничение частоты смены

Рабочий чеклист реализации. Обновляется по ходу выполнения; после закрытия задачи удаляется вместе с папкой `server/changes/0172-unique-nickname/`.

## Подготовка и согласование

- [ ] Создана ветка `change-0172-unique-nickname` от `main`.
- [x] Проведён `grill` (2 раунда, user-first), обновлены инструкции `grill` в `.agents/skills/plan-change/SKILL.md`, закрыты все развилки.
- [ ] Пройден `Spec Reviewer` (`make check-review`), утверждён `spec.md` и зафиксирован хеш `approved.sha256` пользователем (`make approve-spec CHANGE=0172-unique-nickname`).

## Реализация и тесты

- [ ] **Red-фаза TDD:** добавлены падающие unit/e2e-тесты (с привязкой к `REQ-USR-001/002/003/006/012`, `REQ-SYS-003` и `AC-01..AC-07`), зафиксирована выжимка падения.
- [ ] Схема БД: `UniqueConstraint` на `users.email`/`users.nickname`, колонка `users.nickname_change_available_at`, новая таблица `user_nicknames` (`src/db/scheme/user_nickname.py`, `__init__.py`).
- [ ] Конфиг и ошибки: `config.nickname_change_cooldown_ms`, `ErrorType.TooManyRequests` и `Status.retry_after` (`src/request_status.py`), маппинг `429` и заголовок `Retry-After` (`src/api/errors.py`, `src/api/openapi.py`).
- [ ] Логика БД и бэкенд: `extract_duplicate_key_name` (`src/db/rows.py`), `get_username_by_nickname`, `add_user`, `update_nickname`, `get_scalar_fields` (`src/db/user.py`), `get_user_data` (`src/backend.py`).
- [ ] Схемы, маршруты и контракт: `x-no-edge-whitespace` для `_NicknameStr`, `nickname_change_available_at` в `UserDataField`/`UserMeDataResponse` (`src/api/schemas/users.py`), `RouteContract` и докстринги (`src/api/routes/users.py`, `src/api/routes/users_me.py`), перегенерация `server/openapi.json` (`make openapi`).
- [ ] Тесты: позитивные, негативные, граничные, атомарные (`fail_write("INSERT", "user_nicknames")` для `POST /users` и `PATCH /users/me`) и конкурентные unit-/e2e-тесты (включая согласованные правки 7 существующих тестовых файлов из `design.md` §6 через `ALLOW_TEST_CHANGES_PATHS`).

## Проверки и закрытие

- [ ] Форматирование `black`, `make verify` (с согласованными `ALLOW_PROTECTED_PATHS` / `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` зелёные.
- [ ] Пройдено независимое ревью (`dailytelefrog-self-review` + `make check-review`); замечания записаны в `docs/REJECT_LOG.md`.
- [ ] Подтверждены все обязательные AC (`AC-01..AC-08`) и проверены аналогичные места.
- [ ] Изменения поведения перенесены в `server/specs/users.md`, `server/specs/system.md`, обновлены `decisions/0034-nickname-uniqueness-and-cooldown.md` (`implementation` / чеклист) и затронутые ADR (`decisions/0004-rest-api.md`, `decisions/0005-soft-delete.md`, `decisions/0007-input-rules.md`, `decisions/0009-api-atomicity.md`).
- [ ] Папка `server/changes/0172-unique-nickname/` удалена, строка убрана из `server/changes/ROADMAP.md`, выполнен финальный `make verify`, таблица доказательств AC выведена в финальном отчёте в чате, предложено короткое сообщение коммита `#172 ...`.
