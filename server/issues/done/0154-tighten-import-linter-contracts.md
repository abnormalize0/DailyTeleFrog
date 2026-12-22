---
id: 0154
title: Усилить контракты import-linter для api.routes и новых модулей db
areas: [architecture, quality, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-006]
---

# 0154. Усилить контракты `import-linter` для `api.routes` и новых модулей `db`

## Цель

Закрыть пробелы в конфигурации `import-linter`, чтобы на этапе добавления новых доменов (`0086`, `0087`, `0005`, `0003`) Quality Gate автоматически блокировал прямой импорт `sqlalchemy`/`src.db.scheme` из `src.api.routes` и импорт новых модулей `src.db.*` из `src.db.scheme`.

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-006`.

`pyproject.toml:106-148`:
1. Контракт изоляции `src.db.scheme` перечисляет 8 существующих модулей `src.db.{article,article_feed,auth,comment,health,init_db,rows,user}` вручную — добавление нового модуля (например, `src/db/community.py`) оставит его вне защиты.
2. Отсутствует контракт, запрещающий `src.api.routes` (а также `src.api.{errors,decorators,registry,text_rules}`) напрямую импортировать `src.db.scheme` или `sqlalchemy`.

## Инварианты

Однонаправленные границы слоёв из `ARCH_INVARIANTS.md` (`api/routes → backend → db → db/scheme`) автоматически контролируются `import-linter` без ручного обновления списка при добавлении новых модулей `src/db/*.py`.

## Первопричина

Контракты в `pyproject.toml` были записаны через `type = "forbidden"` со статическим списком имён, без отдельного контракта для `src.api.routes`.

## Область изменений

- `pyproject.toml` (секция `[tool.importlinter]`).
- `quality/tests/test_quality_scripts.py` (проверка полноты контрактов и срабатывания запрета).

## Ограничения

- Правка `pyproject.toml` и `quality/tests/` требует явного согласования `ALLOW_PROTECTED_PATHS` / `ALLOW_TEST_CHANGES_PATHS`.
- Сохранить разрешённое исключение для `src.api.schemas.base` (интроспекция длин колонок) и `src.api.shared` (`Engine`/`get_session`).

## Критерии приёмки

- [x] AC-01 (AUD-20261221-0456784-006). В `pyproject.toml` добавлен контракт, запрещающий `src.api.routes` (и вспомогательным `src.api.{errors,decorators,registry,text_rules}`) импортировать `src.db.scheme` и `sqlalchemy`.
- [x] AC-02 (AUD-20261221-0456784-006). Изоляция `src.db.scheme` от любых модулей `src.db.*` работает без ручного перечисления (через `layers`/wildcard в `import-linter` либо автоматический тест полноты списка в `quality/tests/`).

## Проверочные сценарии

- AC-01. Негативная проверка (Red-фаза или тест на временной копии/конфиге): добавление `from src.db import scheme` или `import sqlalchemy` в модуль внутри `src/api/routes/` вызывает отказ `lint-imports`.
- AC-02. Проверка, что добавление нового модуля `src/db/<new>.py`, импортированного из `src/db/scheme/`, гарантированно ловится `lint-imports` или тестом полноты контракта в `quality/tests/`.

## Перед закрытием

Выполнить `make verify` (с согласованными белыми списками) и полный `make test`.

## Итог

- **Ветка** — `issue-0154-tighten-import-linter-contracts`.
- **Что сделано** — в `pyproject.toml` (по согласованию `ALLOW_PROTECTED_PATHS`):
  - в контракте `DB scheme stays isolated from queries and upper layers` ручной список из 8 модулей `src.db.*` заменён на wildcard `"src.db.*"`;
  - добавлен контракт `API routes do not directly import DB scheme or SQLAlchemy` (`allow_indirect_imports = true`) для `src.api.routes -> [src.db.scheme, sqlalchemy]`;
  - добавлен строгий контракт `API core helpers stay isolated from DB scheme and SQLAlchemy` (прямые и транзитивные импорты) для `src.api.{decorators,errors,registry,text_rules} -> [src.db.scheme, sqlalchemy]`;
  - в `quality/tests/test_quality_scripts.py` добавлены unit-тесты с реальным запуском `lint-imports --no-cache` по актуальному `pyproject.toml` на изолированных копиях графа (позитивный кейс с исключениями и негативные кейсы по всем новым правилам).
- **Причины и решения** — ранее `src.db.scheme` защищался статическим перечнем модулей, а `src.api.routes` и вспомогательные модули `src.api.*` не имели контрактов против прямых зависимостей от `src.db.scheme`/`sqlalchemy`. В `import-linter 2.17` wildcard `"src.db.*"` автоматически пропускает пересечение `src.db.scheme ↔ src.db.scheme` и блокирует любые новые модули/подпакеты `src.db.*` (прямо и транзитивно) без ручного сопровождения и без добавления самописных AST-чекеров (`decisions/0019`, §1.1.4). Разделение контрактов `src.api.routes` (`allow_indirect_imports = true`, так как маршруты легитимно импортируют `src.backend`, `src.db.*`, `src.api.shared`, `src.api.schemas`) и `src.api.{decorators,errors,registry,text_rules}` (строгий запрет) обеспечивает максимальную строгость при сохранении разрешённых исключений.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `quality/tests/test_quality_scripts.py::test_import_linter_blocks_routes_direct_scheme_and_sqlalchemy` (clean baseline + 4 негативных кейса) и `test_import_linter_blocks_api_core_helpers_scheme_and_sqlalchemy` (`decorators`/`errors`/`registry`/`text_rules` × `direct_scheme`/`direct_sqlalchemy`/`indirect_via_shared`) — Red (6 failed) → Green (6 passed); `.venv/bin/lint-imports --no-cache --verbose` (`Contracts: 7 kept, 0 broken`) | PASS |
| AC-02 | `quality/tests/test_quality_scripts.py::test_import_linter_blocks_db_scheme_importing_new_db_modules` (`new_module_direct`, `new_subpackage_direct`, `new_module_indirect`) — Red → Green (passed); `.venv/bin/lint-imports --no-cache --verbose` автоматически расширяет `"src.db.*"` на все 10 дочерних модулей/подпакетов `src.db` с пропуском только `src.db.scheme` | PASS |

**Проверенные аналогичные места** — фактический граф `grimp` по `src/` подтверждает 0 прямых импортов `src.db.scheme`/`sqlalchemy` в `src/api/routes/`, 0 прямых и транзитивных в `src/api/{decorators,errors,registry,text_rules}.py`, 0 импортов `src.db.*` (вне `src.db.scheme`) из `src/db/scheme/`; разрешённые исключения `src.api.shared`, `src.api.schemas.base` (а также `INT32_MAX`/`INT64_*` в `src.api.schemas.articles` и `src.api.openapi`) сохранены и проходят `lint-imports` и `make verify`.
**Оставшиеся ограничения** — `src.db/` является namespace-пакетом без `__init__.py` (в `ForbiddenContract` сам родитель `src.db` при добавлении `__init__.py` считается overlap для `src.db.scheme`), а для `src.api.routes` `allow_indirect_imports = true` не ловит гипотетический реэкспорт через промежуточный модуль (`src.api.shared` не реэкспортирует `INT32_MAX`/`Engine`/`Session` в `__all__`).
