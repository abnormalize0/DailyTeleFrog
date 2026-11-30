# Журнал `REJECT` и эскалации ошибок (`server/`)

Правило эскалации: **если один и тот же `Класс ошибки` фиксируется в этом журнале 2 раза, его обязательно нужно эскалировать в детерминированную проверку** (`ruff`, `quality/guard.py`, контрактный тест или ограничение на уровне схемы MySQL).

Файл защищён от удаления и правки существующих строк через `quality/guard.py` (разрешено только дописывание новых строк). Для обновления статуса `open` -> `escalated -> <правило>` после внедрения проверки используй `ALLOW_PROTECTED_CHANGES=1`.

| Дата | Ветка/Задача | Класс ошибки | Суть замечания (1 предложение) | Статус эскалации |
|---|---|---|---|---|
| 2026-11-30 | token-opt-and-escalation | `ast-mock-bypass` | `check_mock_theater` не распознавал `patch.object`/`patch.dict`, `target=`/`a.b.c` и алиасы импорта `patch as p` | escalated -> исправлено в `guard_checks.py` + тест |
| 2026-11-30 | token-opt-and-escalation | `staged-only-bypass` | `check_reject_log_append_only` не проверял staged-версию в индексе (`:{git_path}`) при `base_ref=None` | escalated -> исправлено в `guard_checks.py` + тест |
| 2026-11-30 | token-opt-and-escalation | `silent-fallback-missing-tests` | `_collect_c901_functions` тихо возвращал `[]` при сбое `ruff`, и `audit_prep.py` не был покрыт unit-тестами | escalated -> исправлено в `audit_prep.py` + тест |
| 2026-11-30 | token-opt-and-escalation | `ast-mock-bypass` | `check_mock_theater` не ловил относительные импорты `src/` и `patch.multiple(...)` | escalated -> исправлено в `guard_checks.py` + тест |
| 2026-11-30 | token-opt-and-escalation | `staged-only-bypass` | `check_mock_theater`/`_check_new_test_skips`/новые файлы не читали staged-версию `:{git_path}` | escalated -> исправлено в `guard_checks.py`/`guard.py` + тест |
| 2026-11-30 | token-opt-and-escalation | `audit-prep-ast-docstring-and-backticks` | Поиск дублей не отбрасывал docstring, а `_collect_reject_summary` не чистил бэктики | escalated -> исправлено в `audit_prep.py` + тест |
