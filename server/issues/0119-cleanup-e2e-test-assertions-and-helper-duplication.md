---
id: 0119
title: Усилить проверки в e2e-тестах и устранить дублирование тестовых хелперов
areas: [tests]
date: 2026-12-14
---

# 0119. Усилить проверки в e2e-тестах и устранить дублирование тестовых хелперов

## Задача
Привести слабые проверки в e2e-тестах в соответствие с `ARCH_INVARIANTS.md` (`assert_error` / `assert_ok`), убрать хрупкие захардкоженные `AUTO_INCREMENT`-ID и дублирование вспомогательных функций в тестах.

## Что известно
- **Голый `status_code` вместо `assert_error`:**
  - `tests/routes/test_logging.py:149`: `assert err_answer.status_code == 422, err_answer.text` без проверки формата Problem Details и текста ошибки (`assert_error`).
- **12 прямых `requests.get(...).json()` без `assert_ok`:**
  - `tests/routes/test_articles.py:105, 119, 125, 139, 155, 226, 517`, `tests/routes/test_articles_comments.py:53`, `tests/routes/test_articles_item.py:185`, `tests/routes/test_comments_item.py:249`, `tests/routes/test_users_me.py:280, 284` — при неожиданном `4xx`/`5xx` падают с `KeyError`/`JSONDecodeError` без статуса и тела ответа.
- **28 захардкоженных `AUTO_INCREMENT`-ID (`1`/`2`/`3`/`1001`) в строках `assert_error` e2e-тестов** (при динамическом ID в URL):
  - `tests/routes/test_articles_item.py`, `test_articles_comments.py`, `test_articles_data.py`, `test_articles_like.py`, `test_articles_dislike.py`, `test_comments_data.py`, `test_comments_item.py`, `test_comments_like.py`, `test_comments_dislike.py` — неявно зависят от сброса `AUTO_INCREMENT=1`.
- **Дублирование тестовых хелперов и неполное покрытие проверок модулей:**
  - `_capture_sql` продублирован в 5 файлах (`src/db/tests/test_comment.py:530`, `src/db/tests/test_scheme.py:28`, `src/db/tests/test_user.py:657`, `src/tests/test_query_efficiency.py:21`, `src/tests/test_reaction_counts.py:21`) — стоит вынести в `src/tests/helpers.py`.
  - `_encode_raw_cursor` продублирован в `src/api/tests/test_int_bounds_and_path_validation.py:24` и `tests/routes/test_int_bounds_and_path_validation.py:26`.
  - `src/tests/test_exports.py:15-65` не проверяет `src.api.schemas.__all__` полностью и `src.api.shared.__all__`; `src/tests/test_request_status.py:151-161` (`test_domain_and_db_modules_do_not_import_flask`) не включает более новые модули `src.db.health`, `src.db.init_db`, `src.db.article_feed`, `src.config`, `src.log`.
- Правка существующих тестов потребует согласования `ALLOW_TEST_CHANGES_PATHS`.

## Готово, когда
- В `tests/routes/test_logging.py:149` используется `assert_error`; во всех 12 точках `requests.get(...).json()` сначала вызывается `assert_ok(..., 200)`.
- Захардкоженные ID в `assert_error` перечисленных e2e-тестов заменены на реальные переменные ID из фикстур (`f"... {article_id}"` / `f"... {comment_id}"`).
- `_capture_sql` вынесен в единый хелпер `src/tests/helpers.py`, а `test_exports.py` и `test_request_status.py` охватывают все актуальные модули.
- `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` проходят.
