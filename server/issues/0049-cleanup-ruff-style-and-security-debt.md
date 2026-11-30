---
id: 0049
title: Устранить legacy-предупреждения стиля и безопасности ruff
areas: [api, db, tests, quality]
date: 2026-11-30
---

# 0049. Устранить legacy-предупреждения стиля и безопасности `ruff`

## Задача
Закрыть оставшиеся legacy-предупреждения `ruff` в `src/` и `tests/` (кроме `F401`, `S113` и `C901`, вынесенных в отдельные задачи `0047`, `0048` и `0050`).

## Что известно
По `quality/quality_baseline.json` к этой категории относятся `88` предупреждений:
- `E501` (строки > 88 символов, в т.ч. длинные комментарии и строки): `51`
- `SIM*` (`SIM118`: `10` в `tests/routes/test_articles_item.py`, `SIM300`: `3`, `SIM117`: `2`, `SIM105`: `1`)
- `RUF013` (неявный `Optional`): `4` (`src/api/shared.py`, `tests/conftest.py`, `tests/helpers.py`)
- `UP*` (`UP045`: `3`, `UP012`: `1`, `UP015`: `1`)
- `E714` (`4`) и `E721` (`2`)
- `S104` (`src/api/api.py`), `S105` (`src/db/user.py`), `S110` (`tests/conftest.py`), `S324` (`tests/conftest.py`), `S603` (`src/tests/test_request_status.py`, `tests/conftest.py`) — для легитимных мест (например, тестовый `md5` или `0.0.0.0` до перехода на Gunicorn в `0036`) подобрать безопасный эквивалент или явное решение.

Так как затрагиваются существующие тесты, требуется согласование с пользователем для `quality/guard.py`.

## Готово, когда
- Оставшиеся `88` предупреждений `ruff` (`E501`, `SIM*`, `UP*`, `RUF013`, `E714`/`E721`, `S*`) устранены без подавлений `# noqa`.
- Обновлены `quality/quality_baseline.json` и `QUALITY_DEBT.md`, `make verify` и полный `make test` проходят.
