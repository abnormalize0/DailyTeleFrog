---
id: 0112
title: Вернуть строгий mypy --strict для e2e-тестов (tests/) в Quality Gate
areas: [tests, quality, infra]
date: 2026-12-14
---

# 0112. Вернуть строгий `mypy --strict` для e2e-тестов (`tests/`) в Quality Gate

## Задача
Исправить 117 накопившихся ошибок `mypy --strict` в каталоге `tests/` и включить `tests` в `quality/quality_checks.py::collect_mypy_findings`, чтобы e2e-тесты и `tests/helpers.py` снова проверялись в `make verify` (а закреплённый в `deployment/requirements-dev.txt:8` пакет `types-requests` реально работал).

## Что известно
- `quality/quality_checks.py:145` (`collect_mypy_findings`) запускает `mypy` только на `(["src", "start.py"], ["quality"])` и не включает `tests/`.
- В `deployment/requirements-dev.txt:8` зафиксирован `types-requests==2.33.0.20261030`, хотя `requests` импортируется исключительно в `tests/` (ни в `src/`, ни в `start.py`, ни в `quality/`).
- Ранее `tests/` была приведена к 0 ошибок `mypy --strict` (`issues/done/0052-strict-mypy-typing-tests.md`), но без включения в Quality Gate накопила **117 ошибок в 30 файлах** (`mypy tests`), включая реальные типовые дефекты:
  - `tests/helpers.py:229, 312, 480, 656, 728, 736, 743` (`valid_val[0]` на `object`, `max(default_int, item_min)` на `object`, `set(body_schema.get("required") or [])` на `object`);
  - `tests/conftest.py:223-400` (12 неаннотированных фикстур/функций);
  - `tests/routes/test_atomicity.py:225`, `tests/routes/test_users_me.py:164` и неаннотированные параметры фикстур в `tests/routes/*.py`.
- Задача затрагивает существующие файлы в `tests/` и защищённый `quality/quality_checks.py` — потребует согласования `ALLOW_TEST_CHANGES_PATHS` и `ALLOW_PROTECTED_PATHS` (при этом логика и утверждения тестов меняться не должны, только аннотации типов и безопасное сужение типов в `tests/helpers.py`).

## Готово, когда
- `.venv/bin/python -m mypy tests` проходит с 0 ошибок в строгом режиме (`strict = true`, без `# type: ignore` и без `typing.Any`).
- В `quality/quality_checks.py::collect_mypy_findings` добавлена проверка `tests` (с обновлением unit-тестов в `quality/tests/test_quality_scripts.py`).
- `make verify` (с согласованными `ALLOW_PROTECTED_PATHS` и `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` проходят.
