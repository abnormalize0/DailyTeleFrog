---
id: 0052
title: Привести unit- и e2e-тесты к mypy --strict
areas: [tests, quality]
date: 2026-11-30
---

# 0052. Привести unit- и e2e-тесты к `mypy --strict`

## Задача
Устранить все ошибки строгой типизации `mypy --strict` в unit-тестах (`src/**/tests/`, `src/conftest.py`) и e2e-тестах (`tests/`), добавив аннотации аргументов, возвращаемых значений и фикстур без ослабления логики проверок.

## Что известно
- На момент фиксации baseline в тестах зафиксировано `334` ошибки `mypy --strict`.
- Так как правка затрагивает существующие тестовые файлы (защищённые `quality/guard.py`), перед началом работы необходимо явное согласование с пользователем (`ALLOW_TEST_CHANGES_PATHS="..."` / `ALLOW_PROTECTED_PATHS="..."` для `make verify`).
- Менять утверждения (`assert`) и логику проверок существующих тестов запрещено — добавляются только type hints.

## Готово, когда
- `mypy` в режиме `strict = true` не выдаёт ошибок в `src/**/tests/`, `src/conftest.py` и `tests/`.
- Новые директивы `# type: ignore` не добавлены, все существующие проверки в тестах сохранены без изменений.
- Обновлены `quality/quality_baseline.json` и `QUALITY_DEBT.md`, `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS` / `ALLOW_PROTECTED_PATHS`) и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0052-strict-mypy-typing-tests`
- **Что сделано:**
  - Устранены все `273` ошибки `mypy --strict` в `31` файле тестов (`src/conftest.py`, `src/**/tests/`, `tests/conftest.py`, `tests/helpers.py`, `tests/routes/*.py`) без добавления `# type: ignore`, `typing.Any` и изменения логики проверок.
  - В `src/conftest.py` добавлен `Protocol` `CommitRows`; в `tests/helpers.py` удалён `Any`, добавлены типы/протоколы фикстур (`UserTuple`, `AddUser`, `AddArticle`, `TableRow`, `AddComment`, `LikeArticle`, `FailWrite`, `ReadAllRows`), `_to_query_params` и сужения типов.
  - В `tests/conftest.py` параметризован `subprocess.Popen[bytes]` и добавлены проверки типов возвращаемых значений; в `src/tests/test_request_status.py` добавлен `TypedDict` `_StatusErrorFields`; в `tests/routes/test_articles.py` добавлен хелпер `_get_articles` для контекстной типизации `params`.
  - Обновлены `quality/quality_baseline.json` (`"mypy": {}`) и `QUALITY_DEBT.md` (`0` нарушений `mypy --strict`).
- **Причины и решения:**
  - Для `read_all_rows` выбран `Protocol` `TableRow` с `__getattr__`, чтобы сохранить обращения вида `row.token`/`row.email` в e2e-тестах без `Any` и без переписывания проверок.
  - Для `requests.get(..., params=...)` в `tests/routes/test_articles.py` выделен `_get_articles(params: Mapping[...])`, чтобы mypy выводил узкий тип словаря вместо `dict[str, object]`.
  - Все 4 `MINOR`-замечания ревьюера устранены (явное приведение и fail-fast проверки в `_to_query_params`/`_assert_rejected`, явный `assert isinstance` в `test_delete_expired_tokens`, актуализация `Returns:` в докстрингах `conftest.py`).
