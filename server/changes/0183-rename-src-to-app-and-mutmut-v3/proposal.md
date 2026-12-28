---
id: 0183
title: Переименовать корневой пакет src/ в app/ и перейти на mutmut 3.10
areas: [architecture, tests, quality, docs]
date: 2026-12-28
priority: P2
spec_required: false
recommended_model: sonnet
---

# 0183. Переименовать корневой пакет `src/` в `app/` и перейти на `mutmut 3.10`

## Цель

Устранить конфликт имени корневого Python-пакета `src` с `mutmut 3.x` (который жёстко запрещает импорты вида `src.*`, считая `src/` PEP-517 контейнером), переименовав пакет `server/src/` в `server/app/`, обновить `mutmut` с `2.5.1` до `3.10.0` (параллельный `fork`-трамплин и выборочный запуск затронутых тестов — ускорение в ~10–30×) и подтвердить ускорение мутационного прогона на `app/request_status.py`.

## Контекст

- В задаче `#0182` был внедрён `mutmut`, однако `mutmut 3.10.0` падает на `assert not name.startswith("src.")` в `mutmut/stats.py:165` и обрезает префикс `src.` в `mutmut/utils/format_utils.py:74`.
- Откат на `mutmut 2.5.1` работает, но однопоточно и с холодным перезапуском `pytest` на каждого мутанта (`83` мутанта в `request_status.py` заняли `3м 06с`).
- Переименование корневого пакета `server/src/` → `server/app/` не меняет внешний HTTP-контракт, `openapi.json` и схему БД (`spec_required: false`).

## Область изменений

- Перемещение `server/src/` → `server/app/` и обновление внутренних импортов (`from src...` → `from app...`, `import src...` → `import app...`).
- Обновление конфигов, сборочных и quality-скриптов: `pyproject.toml`, `Makefile`, `deployment/code_server.dockerfile`, `deployment/requirements-test.txt` (`mutmut==3.10.0`), `start.py`, `quality/{guard,guard_checks,quality_checks,quality_gate,cycle_check,audit_prep,check_coverage,test_approval,vulture_whitelist}.py`, `tests/{conftest,helpers}.py`.
- Обновление импортов и путей в 20 защищённых тестах групп 1–4 (через закоммиченный `approved_tests.json`).
- Обновление актуальных инструкций и документации: `AGENTS.md`, `ARCH_INVARIANTS.md`, `.agents/skills/*/SKILL.md`, `README.md`, `docs/dev-commands.md`, `docs/audit-methodology.md`, `specs/_templates/{design,tasks}.md` (исторические записи `docs/REJECT_LOG.md`, `docs/audits/*` и `decisions/*` не переписываются).

## Ограничения

- Внешнее поведение API, `openapi.json` и схема БД не меняются.
- Для `client/` изменений нет.
- Все 50/50 `REQ-ID` и уровневые пороги покрытия (`Tier 1 ≥ 95%` / пол `≥ 90%`, `Tier 2 ≥ 85%`, `Tier 3 ≥ 70%`, общий `app/` `≥ 90%`) сохраняются.

## Критерии приёмки

- [ ] AC-01. Корневой каталог и Python-пакет переименованы из `server/src/` в `server/app/`; в коде `app/`, `tests/`, `quality/`, `start.py`, `Makefile`, `pyproject.toml`, `deployment/code_server.dockerfile` не осталось устаревших импортов/путей на `src/` (кроме исторических архивов `docs/REJECT_LOG.md`, `docs/audits/*`, `decisions/*` и тестовых фикстур, намеренно проверяющих чужие пути).
- [ ] AC-02. `deployment/requirements-test.txt`, `pyproject.toml` (`[tool.mutmut]`) и `Makefile` (`make mutate`) переведены на `mutmut==3.10.0`; дымовой/полный прогон `make mutate` на `app.request_status.*` проходит в Docker без ошибок и предупреждений deprecation с измеримым ускорением относительно `3м 06с` (`mutmut 2.5.1`).
- [ ] AC-03. `make verify`, полный `make test` и `make test-cov` (`COVERAGE GATE PASSED`, все 3 Tier + общий `app/` ≥ 90%) проходят с кодом `0`.
- [ ] AC-04. Все 20 правок защищённых тестов групп 1–4 проведены через закоммиченный `approved_tests.json`, а правки защищённых конфигов/скриптов/правил — через согласованный `ALLOW_PROTECTED_PATHS`.
