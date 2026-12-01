---
id: 0051
title: Привести производственный код src/ к mypy --strict
areas: [api, db, logging, quality]
date: 2026-11-30
---

# 0051. Привести производственный код `src/` к `mypy --strict`

## Задача
Устранить все ошибки строгой типизации `mypy --strict` в производственном коде (`src/` без `tests/`), не добавляя `# type: ignore` и необоснованного `typing.Any`.

## Что известно
- Выполняется **после** задачи [0047](0047-explicit-all-exports-scheme-and-routes.md), которая массово снимет ошибки `attr-defined` для моделей `src.db.scheme`.
- На момент фиксации baseline в производственном коде `src/` зафиксировано `433` ошибки `mypy --strict`, основные файлы:
  - `src/db/user.py` (`103`), `src/db/article.py` (`79`), `src/db/comment.py` (`65`), `src/db/auth.py` (`21`);
  - `src/api/shared.py` (`35`), `src/backend.py` (`32`), `src/api/api_info.py` (`24`);
  - `src/api/routes/*.py` (`users_me.py`, `articles.py`, `comments_item.py`, `articles_data.py`, `users_me_password.py`, `users_me_email.py` и др.), `src/log.py` (`6`), `src/request_status.py` (`3`).

## Готово, когда
- `mypy` в режиме `strict = true` не выдаёт ни одной ошибки во всех производственных файлах `src/` и `start.py`.
- Новые директивы `# type: ignore` не добавлены.
- Обновлены `quality/quality_baseline.json` и `QUALITY_DEBT.md`, `make verify` и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0051-strict-mypy-typing-src`
- **Что сделано:**
  - Устранены все `109` ошибок `mypy --strict` в производственном коде (`src/` без тестов и `start.py`) без добавления `# type: ignore` и `typing.Any`.
  - Параметризованы общие типы и возвращаемые значения в `src/request_status.py`, `src/api/errors.py`, `src/api/shared.py`, `src/log.py` (`ParamSpec`/`TypeVar`), `src/backend.py`, `src/db/rows.py`, `src/db/auth.py`, `src/db/comment.py`, `src/db/article.py`, `src/db/user.py`.
  - Размеры всех 4 крупных модулей удержаны в пределах baseline (`src/backend.py` уменьшен с `599` до `593` строк за счёт `_collect_fields`, `src/db/article.py` — `579`, `src/db/comment.py` — `555`, `src/db/user.py` — `1056`).
  - По согласованию с пользователем (`ALLOW_TEST_CHANGES_PATHS`) добавлено минимальное сужение типов в `src/api/tests/test_shared.py`, `src/db/tests/test_article.py`, `src/db/tests/test_comment.py`, где строгие возвращаемые типы `src/` проявили ранее скрытые под `Any` ошибки.
  - Обновлены `quality/quality_baseline.json` (долг `mypy` снижен с `390` до `273`, только в тестах) и `QUALITY_DEBT.md`.
- **Причины и решения:**
  - `src/api/routes/*.py` (`23` ошибки `no-any-return`) и `src/api/api.py` (`2` ошибки `assignment`) исправлены автоматически за счёт строгой типизации `src/api/shared.py` (`db_url: str | None`, `require_auth`, `optional_auth`, `read_body`, `read_query`).
  - В `src/db/user.py` отказ от `.scalar()` в `get_username_by_email` и `_get_user_field` в пользу `.first()` и `row[0]` убрал `no-any-return` и `explicit-any` без `cast`/`Any`.
  - В `src/log.py` использование `ParamSpec` и `_R | Response` в `safe_api` сохранило совместимость с `src/tests/test_log.py` без `Any`.
