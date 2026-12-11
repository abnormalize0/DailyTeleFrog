---
id: 0103
title: Удалить продакшн-мёртвый код, скрытый от vulture юнит-тестами
areas: [api, db, tests]
date: 2026-12-11
---

# 0103. Удалить продакшн-мёртвый код, скрытый от `vulture` юнит-тестами

## Задача
Очистить `src/` и `start.py` от функций и алиасов, которые больше не вызываются в продакшн-коде после предыдущих рефакторингов (`0022`, `0023`, `0036`, `0040`, `0090`), но не детектируются `vulture` из-за оставшихся ссылок в юнит-тесте.

## Что известно
Аудитом выявлены 13 публичных (и 1 внутренний) символов без вызовов в продакшн-коде:
- `src/db/user.py`: `get_email` (1031), `get_nickname` (1073), `get_description` (1090), `get_avatar` (1107), `get_creation_date` (1234) и внутренний `_get_user_field` (965) — заменены на `user.get_scalar_fields` в `0022`.
- `src/db/article.py`: `rating` (395); `src/db/comment.py`: `rating` (785) — заменены на `reaction_counts` в `0023`.
- `src/backend.py`: `get_article_preview` (581) — заменена на пакетную `article.previews_by_ids` в `feed_get`.
- `src/api/text_rules.py`: `stored_size` (29); `src/api/schemas/base.py`: `make_max_bytes_validator` (125); `src/api/validation.py`: `collect_field_errors` (280) — остались после `0090` (переход на `serialize_valid_json` и нативный Pydantic v2; `collect_field_errors` используется только как тестовый шорткат в `src/api/tests/test_shared.py`).
- `src/config.py`: `log_directory` (36); `start.py`: `set_up_loggers` (14) — остались после `0040` и `0036`.
- Перед удалением уточнить на коротком grill, какие из этих функций стоит оставить (например, если `collect_field_errors` удобнее перенести в тестовый хелпер), и согласовать `ALLOW_TEST_CHANGES_PATHS` для обновления затронутых юнит-тестов.

## Готово, когда
- Согласованный список продакшн-мёртвых функций удалён из `src/` и `start.py` (а тестовые шорткаты при необходимости перенесены в тестовые хелперы).
- Затронутые юнит-тесты обновлены без потери покрытия реального продакшн-кода.
- `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` проходят.
