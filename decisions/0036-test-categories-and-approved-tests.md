---
id: 0036
title: Пять категорий тестов, изоляция e2e-фикстуры и Human Gate approved_tests.json
status: accepted
implementation: done
scope: [backend]
areas: [tests, quality, db]
files: [server/tests/, server/src/tests/, server/src/api/tests/, server/src/db/tests/, server/src/conftest.py, server/quality/guard.py, server/quality/test_approval.py, server/quality/quality_checks.py, server/quality/verify.sh, server/Makefile, server/pyproject.toml, server/AGENTS.md, server/ARCH_INVARIANTS.md]
date: 2026-12-27
updated: 2026-12-28
superseded_by:
supersedes: 0010
---

# 0036. Пять категорий тестов, изоляция e2e-фикстуры и Human Gate `approved_tests.json`

Заменяет [0010](0010-unit-tests.md): сохраняет работу с настоящей MySQL без моков и SQLite, откатываемую fixture `session`, исключение `src/**/tests/` из prod-образа и уникальные имена тестовых файлов, но вводит 5 категорий тестов, двухуровневую защиту в `quality/guard.py` и Human Gate `approved_tests.json` вместо env-флага `ALLOW_TEST_CHANGES_PATHS`.

## Правило для агента
- Раскладывай тесты строго по 5 категориям:
  1. `tests/spec/{routes,contracts}/` (`spec`, защищена) — требования из `server/specs/` и `decisions/`;
  2. `tests/security/{e2e,db}/` (`security`, защищена) — атомарность, конкурентность, согласованность чтений и безопасность;
  3. `tests/infra/{perf,ops}/` (`infra` / `perf`, защищена) — планы `EXPLAIN`, `O(1)` SQL, сериализация и окружение (`db_guard`, `wsgi`, `init_db`, `start`);
  4. `tests/quality/` и `quality/tests/` (`quality`, защищена) — статические проверки транзакций, `__all__`, хелперов и скриптов Quality Gate;
  5. `src/**/tests/` (`internal`, редактируема свободно) — внутренние unit-тесты реализации рядом с модулем.
- Для защищённых групп 1–4 разрешено дописывание новых тестов (`+`-строки и новые файлы), но запрещены правка/удаление существующих строк, удаление и переименование без закоммиченного пользователем `server/changes/<slug>/approved_tests.json` (`make approve-test-change CHANGE=<slug> FILE=<path> REASON="..."`).
- Внутренние тесты группы 5 (`src/**/tests/`) разрешено свободно редактировать, рефакторить и удалять вместе с кодом. Запреты на `skip`/`xfail`, моки внутренних слоёв (`src`, `sqlalchemy`, `flask`) и директивы подавления (`# noqa`, `# type: ignore`) действуют безусловно для всех 5 групп.

## Контекст
В [0010](0010-unit-tests.md) и прежнем `quality/guard.py` все существующие тесты защищались одинаково, а обход работал через переменную окружения `ALLOW_TEST_CHANGES_PATHS`. Это привело к двум проблемам:
1. При каждом багфиксе или рефакторинге вместо обновления внутренних unit-тестов создавались новые разрозненные файлы — объём тестов вырос до 30 428 строк (90 файлов, в 2.3 раза больше `src/`).
2. Env-флаг `ALLOW_TEST_CHANGES_PATHS` технически не гарантировал участие пользователя и не сохранял в истории Git причину изменения критичного spec-/perf-/quality-теста.
3. Из-за `autouse=True` фикстуры `server` в корневом `tests/conftest.py` чистые Python-тесты хелперов перезапускали Gunicorn и пересоздавали схему MySQL.

## Решение

### 1. Пять категорий тестов и раскладка каталогов
- **Группа 1 — `spec` (`tests/spec/`, защищена):**
  - `tests/spec/routes/` — e2e-тесты HTTP-маршрутов и доменных сценариев (`collect_missing_route_tests()` проверяет парный `test_<route>.py` здесь);
  - `tests/spec/contracts/` — быстрые контрактные тесты OpenAPI 3.1, CORS, фидов и `CHECK`/collation схемы БД (без Gunicorn).
- **Группа 2 — `security` (`tests/security/`, защищена):**
  - `tests/security/e2e/` — `test_atomicity.py` и `test_concurrency.py` (с Gunicorn);
  - `tests/security/db/` — `test_consistent_reads.py` и `test_reactions.py` (прямая MySQL через `session`/`commit_rows`, без Gunicorn).
- **Группа 3 — `infra` (`tests/infra/`, защищена):**
  - `tests/infra/perf/` — `EXPLAIN`, `O(1)` число SQL-запросов, бюджет сериализации `body`/`article_preview` (без Gunicorn);
  - `tests/infra/ops/` — защита рабочей БД (`db_guard`), WSGI, инициализация Engine и схемы БД, `start.py`.
- **Группа 4 — `quality` (`tests/quality/` и `quality/tests/`, защищена):**
  - `tests/quality/` — статическая проверка транзакций (`test_transactions.py`), полнота `__all__` (`test_exports.py`), контракт `tests/helpers.py` (`test_helpers_contract.py`);
  - `quality/tests/` — тесты скриптов `quality/*.py` и хостового `deployment/scoped_env.py`.
- **Группа 5 — `internal` (`src/**/tests/`, свободно редактируема):**
  - unit-тесты внутренних модулей (`src/tests/`, `src/api/tests/`, `src/db/tests/`), которые по-прежнему отфильтровываются из prod-образа `code_server:1.0`.

Pytest-маркеры (`spec`, `security`, `infra`, `perf`, `quality`, `internal`) регистрируются в `pyproject.toml` и проставляются автоматически в `tests/conftest.py` и `src/conftest.py` по пути файла.

### 2. Изоляция `autouse=True` фикстуры `server`
В корневом `tests/conftest.py` фикстура `server` (запуск Gunicorn и `reset_test_schema`) **не** имеет `autouse=True`; там же предоставлены DB-фикстуры `session`, `commit_rows` и `add_user` (ORM) для не-e2e категорий. Автозапуск `server` и HTTP-версия `add_user` (`e2e_add_user`) включены только в локальных `tests/spec/routes/conftest.py` и `tests/security/e2e/conftest.py`. Быстрые тесты без БД (`quality/tests`, `tests/quality`, `test_openapi_contract.py`, `test_cors_contract.py`, `test_article_feeds_contract.py`, `test_start.py`) запускаются локально в `make verify`.

### 3. Двухуровневая защита и Human Gate `approved_tests.json`
- `quality/guard.py` + `quality/test_approval.py` классифицируют тесты по пути (fail-closed: любой прочий `tests/**/*.py` считается защищённым `spec`, а `**/conftest.py`, `tests/helpers.py` и `app/tests/db_guard.py` защищены как инфраструктурные файлы через закоммиченный `approved_protected.json` / `make approve-protected`).
- Env-флаг `ALLOW_TEST_CHANGES_PATHS` удалён и приводит к ошибке `GUARD ERROR`.
- Для правки, удаления или перемещения файла из групп 1–4 **только пользователь** выполняет:
  ```bash
  make approve-test-change CHANGE=<slug> FILE=<path[,path2]> REASON="<причина>"
  ```
  и коммитит `server/changes/<slug>/approved_tests.json` с `{path, base_sha256, reason}`.
- `quality/guard.py` защищает `changes/*/approved_tests.json` строго относительно `HEAD` (как `approved.sha256` в `quality/spec_guard.py`) и читает действующие одобрения только из `HEAD` (допуская полное удаление папки `changes/<slug>/` при закрытии задачи). Попытка перенести файл из групп 1–4 в `src/**/tests/` ловится на исходном пути переименования (`R`) и блокируется.

## Почему
- **Физические каталоги вместо ручных декораторов:** не требуют новых AST-чекеров ([0019](0019-accepted-risks-and-open-backlog.md), §1.1), очевидны в `git diff --stat`, позволяют запускать категории по отдельности и исключают «тихое снятие маркера».
- **Human Gate через Git-коммит (`HEAD`):** в отличие от env-флага, агент не может сам выписать себе разрешение и пройти `make verify`, а причина каждой правки критичного теста навсегда фиксируется в истории Git.
- **Свободный рефакторинг группы 5:** устраняет главную причину раздувания и дублирования unit-тестов без ослабления гарантий спеков, безопасности и производительности.

## Варианты

### Вариант A (выбран): 5 каталогов + `approved_tests.json` от `HEAD`
- Плюсы: простая реализация без AST-парсинга маркеров, реальный Human Gate поверх Git, изоляция Gunicorn только для e2e, свободный рефакторинг внутренних тестов.
- Минусы: разовый перенос файлов и обновление путей в инструментах и документации (`#181`).

### Вариант B: маркеры `@pytest.mark.*` в старой структуре + env-флаг с `REASON`
- Плюсы: не нужно переносить файлы.
- Минусы: требует сложного AST-диффера для защиты самих декораторов от снятия; env-флаг агент может передать сам, а не-e2e тесты в `tests/` по-прежнему страдают от общего `autouse` Gunicorn.
- Почему не выбран: слабее по гарантиям и противоречит заморозке самописных AST-чекеров в `0019`.

## Последствия
- Новые e2e-тесты API-маршрутов кладутся в `tests/spec/routes/test_<ресурс>.py`, тесты атомарности и конкурентности — в `tests/security/e2e/`.
- Запуск по категориям: `make test-category CATEGORY=spec|security|infra|perf|quality|internal`.
- Базовые правила из [0010](0010-unit-tests.md) (настоящая MySQL без SQLite/моков, `session` с откатом, полная сверка текстов ошибок, очистка `src/**/tests/` в prod-образе, уникальные имена `test_*.py`) сохраняются без изменений.

## Условия пересмотра
- Если проект перейдёт на внешний CI с CODEOWNERS/защищёнными ветками, часть проверок `approved_tests.json` можно будет дополнить проверками на стороне CI.
