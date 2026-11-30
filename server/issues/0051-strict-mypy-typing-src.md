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
