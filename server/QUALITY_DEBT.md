# Отчёт по legacy-долгу качества (`server/`)

Этот файл фиксирует исходное состояние долга, выявленного при включении строгого Quality Gate (`make verify`).
Для `quality/quality_baseline.json` действует принцип **zero-growth**: новые нарушения в baseline добавлять запрещено — долг может только уменьшаться отдельными изолированными задачами.

## Сводка на момент фиксации baseline

| Проверка | Всего нарушений | Затронуто файлов | Политика |
|---|---:|---:|---|
| `black` | 0 | 0 | Строго (без baseline) |
| `import-linter` (границы слоёв) | 0 | 0 | Строго (без baseline) |
| Циклические импорты `src/` | 0 | 0 | Строго (без baseline) |
| `vulture` (мёртвый код, `>= 60%`) | 0 | 0 | Сравнение с baseline (Flask-декораторы и `cors` в whitelist) |
| `ruff` (линтер + `C901 <= 10`) | 86 | 34 | Рост в файле запрещён |
| `mypy --strict` | 396 | 56 | Рост в файле запрещён |
| Размер файлов (`> 400` строк) | 4 файла | 4 | Рост сверх baseline запрещён |
| Директивы подавления (`# noqa`, `# type: ignore`) | 8 | 3 | Новые директивы запрещены |

---

## Детализация по категориям

### 1. Файлы сверх лимита `400` строк (`4` файла в `src/`)
- `src/db/user.py`: **1056** строк
- `src/db/article.py`: **706** строк
- `src/backend.py`: **599** строк
- `src/db/comment.py`: **555** строк

### 2. Сложность и заметные предупреждения `ruff` (`86` всего)
Основная масса приходится на `E501` (`47` длинных строк) и `SIM118` (`10`); все `305` предупреждений `S113` (`requests.*` без `timeout=`) устранены.

Отдельные точки внимания:
- **Цикломатическая сложность `C901 > 10` (`3` функции):**
  - `src/db/article.py` (1 функция)
  - `src/request_status.py` (1 функция)
  - `tests/helpers.py` (1 функция)
- **Неявный `Optional` (`RUF013`, `3`):** `tests/conftest.py` (2), `tests/helpers.py` (1).
- **Широкий `except Exception` (`BLE001`, `2`):** `src/log.py` (1), `tests/conftest.py` (1).
- **Безопасность / прочее:** `src/api/api.py` (`S104` — bind `0.0.0.0`), `src/db/user.py` (`S105`), `src/tests/test_request_status.py` (`S603`), `tests/conftest.py` (`S603`).

### 3. Строгая типизация `mypy --strict` (`396` всего)
Основные категории:
- `type-arg`: 228 (непараметризованные `dict`, `list`, `tuple`, `Status` и т.п.)
- `arg-type`: 67
- `no-any-return`: 28
- `union-attr`: 27
- `explicit-any` (`disallow_any_explicit`): 11 (`src/log.py` — 4, `tests/helpers.py` — 4, `src/db/user.py` — 1, `src/conftest.py` — 1, `tests/conftest.py` — 1)
- `attr-defined`: 8 (обращения к полям/атрибутам без явных типов)
- Остальные (`assignment`, `no-untyped-call`, `operator`, `index`, `var-annotated`, `misc`, `unreachable`, `call-overload`, `return-value`): 27

### 4. Существующие директивы подавления (`8` штук в `3` файлах)
- `src/tests/test_request_status.py`: `6` × `# type: ignore[arg-type]` (намеренная передача невалидных типов в негативных unit-тестах)
- `src/api/api.py`: `1` × `# noqa: F401` (side-effect импорт `routes`)
- `src/api/tests/test_api_info.py`: `1` × `# noqa: F401` (side-effect импорт `src.api.api`)

---

## Как уменьшать долг безопасно
1. Не смешивать чистку долга с фичами: заводить отдельные изолированные задачи (например, «вычистить `F401` и `E501`», «добавить `timeout=` в `requests` в `tests/helpers.py` и `tests/routes/`», «декомпозировать `src/db/user.py`»).
2. После уменьшения нарушений `quality_gate.py` выведет подсказку с файлами, где счётчик снизился — тогда можно осознанно обновить `quality/quality_baseline.json` командой `.venv/bin/python quality/quality_gate.py --write-baseline` и прогнать `ALLOW_PROTECTED_PATHS=server/quality/quality_baseline.json make verify` (после явного согласования с пользователем; добавлять новые нарушения в baseline запрещено).
