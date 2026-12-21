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

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-006`.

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

- [ ] AC-01 (AUD-20261221-0456784-006). В `pyproject.toml` добавлен контракт, запрещающий `src.api.routes` (и вспомогательным `src.api.{errors,decorators,registry,text_rules}`) импортировать `src.db.scheme` и `sqlalchemy`.
- [ ] AC-02 (AUD-20261221-0456784-006). Изоляция `src.db.scheme` от любых модулей `src.db.*` работает без ручного перечисления (через `layers`/wildcard в `import-linter` либо автоматический тест полноты списка в `quality/tests/`).

## Проверочные сценарии

- AC-01. Негативная проверка (Red-фаза или тест на временной копии/конфиге): добавление `from src.db import scheme` или `import sqlalchemy` в модуль внутри `src/api/routes/` вызывает отказ `lint-imports`.
- AC-02. Проверка, что добавление нового модуля `src/db/<new>.py`, импортированного из `src/db/scheme/`, гарантированно ловится `lint-imports` или тестом полноты контракта в `quality/tests/`.

## Перед закрытием

Выполнить `make verify` (с согласованными белыми списками) и полный `make test`.
