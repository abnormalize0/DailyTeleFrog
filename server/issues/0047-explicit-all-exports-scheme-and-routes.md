---
id: 0047
title: Явные __all__-экспорты в src/db/scheme/__init__.py и src/api/routes/__init__.py
areas: [api, db, quality]
date: 2026-11-30
---

# 0047. Явные `__all__`-экспорты в `src/db/scheme/__init__.py` и `src/api/routes/__init__.py`

## Задача
Определить явный `__all__` в `src/db/scheme/__init__.py` и `src/api/routes/__init__.py`, чтобы легализовать реэкспорт моделей и модулей маршрутов без предупреждений `ruff F401` и ошибок `mypy [attr-defined]`.

## Что известно
- По текущему `quality/quality_baseline.json` в `src/db/scheme/__init__.py` и `src/api/routes/__init__.py` зафиксировано по `17` предупреждений `ruff F401` (всего `34`).
- Из-за отсутствия `__all__` в `src/db/scheme/__init__.py` строгий `mypy --strict` выдаёт `Module "src.db.scheme" does not explicitly export attribute ... [attr-defined]` во всех файлах `src/db/*.py`, `src/api/api_info.py` и `src/api/shared.py` (массовая часть от `314` ошибок `attr-defined`).

## Готово, когда
- В `src/db/scheme/__init__.py` и `src/api/routes/__init__.py` задан полный актуальный `__all__`.
- Все `34` предупреждения `ruff F401` и связанные ошибки `mypy [attr-defined]` устранены.
- Обновлены `quality/quality_baseline.json` и `QUALITY_DEBT.md` (с согласованием правки защищённых файлов через `ALLOW_PROTECTED_CHANGES=1 make verify`), полный `make test` проходит.
