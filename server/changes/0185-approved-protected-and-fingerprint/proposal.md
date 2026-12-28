---
id: 0185
title: Заменить ALLOW_PROTECTED_PATHS на approved_protected.json и добавить make fingerprint
areas: [quality, security, docs]
date: 2026-12-28
priority: P2
spec_required: false
recommended_model: pro
---

# 0185. Заменить `ALLOW_PROTECTED_PATHS` на `approved_protected.json` и добавить `make fingerprint`

## Цель

Убрать последний оставшийся env-флаг обхода защиты (`ALLOW_PROTECTED_PATHS`) в `quality/guard.py`, переведя одобрение правок защищённых конфигов, скриптов `quality/`, правил и `conftest.py` на закоммиченный пользователем манифест `changes/<slug>/approved_protected.json` (`make approve-protected`) по единой fail-closed схеме с `approved.sha256` и `approved_tests.json`, а также добавить в `Makefile` цель `make fingerprint`, чтобы вычисление `target_fingerprint` работало без префикса `PYTHONPATH=.:quality` и не ломало авто-одобрение команд.

## Контекст и проблема

1. **Асимметрия защиты Human Gate:**
   - спеки (`proposal.md`, `spec.md`, `design.md`) защищены закоммиченным `approved.sha256` (`make approve-spec`);
   - защищённые тесты групп 1–4 защищены закоммиченным `approved_tests.json` (`make approve-test-change`, env-флаг `ALLOW_TEST_CHANGES_PATHS` удалён в `#0181`);
   - защищённые конфиги/скрипты/правила (`pyproject.toml`, `Makefile`, `AGENTS.md`, `ARCH_INVARIANTS.md`, `.gitignore`, `deployment/requirements-dev.txt`, `.agents/**`, `quality/*.py`, `**/conftest.py`, `tests/helpers.py`, `app/tests/db_guard.py`) всё ещё используют env-флаг `ALLOW_PROTECTED_PATHS="..."` и CLI-флаг `--allow-protected-path`. Это:
     - позволяет агенту технически самому подставить env-флаг в командную строку;
     - заставляет передавать длинный префикс `ALLOW_PROTECTED_PATHS="..." make verify`, который каждый раз сбрасывает префиксное авто-одобрение (`Always allow`) у пользователя.
2. **Ручное подтверждение `spec_guard.py fingerprint`:**
   - в `.agents/skills/dailytelefrog-self-review/SKILL.md` и `plan-change/SKILL.md` вызов записан как `PYTHONPATH=.:quality python3 quality/spec_guard.py fingerprint --mode ...`, хотя `spec_guard.py` импортирует только соседний `guard_git.py` и не нуждается в `PYTHONPATH`;
   - префикс `PYTHONPATH=...` ломает авто-одобрение, а отдельной цели `make fingerprint` в `Makefile` нет.

Выбран `spec_required: false`, поскольку внешнее поведение HTTP API, `openapi.json` и схема БД не меняются — задача касается инструментов Quality Gate и процесса разработки.

## Инварианты

- **Защита `approved_protected.json` строго от `HEAD`:** аналогично `approved.sha256` (`spec_guard.py`) и `approved_tests.json` (`test_approval.py`), любые незакоммиченные изменения (`?`/`A`/`M`/`D`) в `changes/*/approved_protected.json` (в working tree и в git-индексе) блокируются `guard.py`, за исключением полного удаления папки `changes/<slug>/` при закрытии задачи.
- **Fail-closed при использовании старых флагов:** `ALLOW_PROTECTED_PATHS`, `ALLOW_PROTECTED_CHANGES` и `--allow-protected-path` отклоняются с понятной ошибкой и подсказкой команды `make approve-protected CHANGE=<slug> FILE=<path[,path2]> REASON="..."`.
- **Поддержка всех операций над защищёнными файлами:**
  - правка/удаление существующего защищённого файла (`base_sha256` = 64-символьный SHA-256 файла на базе ветки `merge-base main HEAD`, нормализованный по LF);
  - добавление нового защищённого файла (например, нового `quality/foo.py` или `app/conftest.py`) — `base_sha256: null` (или явный маркер отсутствия файла на базе, с проверкой, что на базе файла действительно нет);
  - переименование/перемещение защищённого файла (`old -> new`) — проверка одобрения исходного и целевого пути;
  - сохранение запретов на директивы подавления (`# noqa`, `# type: ignore`), `skip`/`xfail`, моки внутренних модулей и изменения вне `server/`/`decisions/` — `approved_protected.json` их не ослабляет.
- **Обратная совместимость с `approved_tests.json` и `approved.sha256`:** оба существующих манифеста и их команды (`make approve-spec`, `make approve-test-change`) продолжают работать без изменений.
- **Команда `make fingerprint`:** работает из `server/` без внешнего `PYTHONPATH`, поддерживает `MODE=diff_review` (по умолчанию) и `MODE=spec_review CHANGE=<slug>`, а также опциональный `BASE=<ref>`.

## Область изменений

- `quality/test_approval.py` (или новый общий модуль `quality/protected_approval.py` с переиспользованием общей логики парсинга/проверки `HEAD` из `test_approval.py`):
  - генерация и fail-closed валидация `changes/<slug>/approved_protected.json` (проверка `is_protected_file(path)`, непустой `reason`, `base_sha256` относительно базы ветки или `null` для новых защищённых файлов, защита от незакоммиченных `?`/`A`/`M`/`D` и от частичного удаления);
  - CLI для `make approve-protected CHANGE=<slug> FILE=<path[,path2]> REASON="..."`.
- `quality/guard.py`:
  - убрать `ALLOW_PROTECTED_PATHS` и `--allow-protected-path` (fail-closed сообщение с подсказкой `make approve-protected`);
  - проверять защищённые файлы по закоммиченному `approved_protected.json` из `HEAD`.
- `Makefile`:
  - добавить цель `approve-protected` (`CHANGE`, `FILE`, `REASON`);
  - добавить цель `fingerprint` (`MODE` по умолчанию `diff_review`, опционально `CHANGE`, `BASE`).
- `quality/tests/test_quality_scripts.py`:
  - обновить существующие тесты `ALLOW_PROTECTED_PATHS` / `--allow-protected-path` на fail-closed отказ + добавить позитивные и негативные тесты для `approved_protected.json` (untracked/staged/modified/deleted/bad-sha/new-protected-file/rename/full-change-removal), `make approve-protected` и `make fingerprint` (требует одобрения `quality/tests/test_quality_scripts.py` через `approved_tests.json`).
- Документация и скиллы:
  - `AGENTS.md`, `docs/dev-commands.md`, `.agents/skills/dailytelefrog-self-review/SKILL.md`, `.agents/skills/plan-change/SKILL.md`, `.agents/skills/run-change/SKILL.md`, `.agents/skills/dailytelefrog-backend/SKILL.md` — заменить `ALLOW_PROTECTED_PATHS` на `make approve-protected` (`approved_protected.json`) и заменить `PYTHONPATH=.:quality python3 quality/spec_guard.py fingerprint ...` на `make fingerprint`.
  - При необходимости отметить переход в `decisions/0036-test-categories-and-approved-tests.md` (или смежном ADR).

## Ограничения

- Продакшн-код `app/`, `openapi.json`, схема БД и `client/` не меняются.
- При старте самой задачи `#0185` она является последней задачей, использующей текущий `ALLOW_PROTECTED_PATHS` (до момента переключения `guard.py`) либо коммитится с новым `approved_protected.json` после реализации; правка `quality/tests/test_quality_scripts.py` оформляется через `make approve-test-change`.
- Для разовых задач без папки в `changes/` (если нужно поправить защищённый файл) правка оформляется через короткую задачу в `changes/` либо выполняется пользователем вручную.

## Критерии приёмки

- [ ] AC-01. Реализованы `make approve-protected CHANGE=<slug> FILE=<path[,path2]> REASON="..."` и закоммиченный манифест `changes/<slug>/approved_protected.json` с проверкой `is_protected_file`, непустой `reason`, `base_sha256` (включая сценарий нового защищённого файла) и защитой самого манифеста строго от `HEAD` (`?`/`A`/`M`/`D` блокируются, полное удаление `changes/<slug>/` разрешено).
- [ ] AC-02. Старые обходы `ALLOW_PROTECTED_PATHS`, `ALLOW_PROTECTED_CHANGES` и `--allow-protected-path` отклоняются `quality/guard.py` fail-closed с подсказкой `make approve-protected`; `approved_protected.json` не ослабляет проверки тестов групп 1–4, подавлений (`# noqa`/`# type: ignore`), `skip`/`xfail`, моков и границ `server/`.
- [ ] AC-03. Добавлена цель `make fingerprint` (`MODE=diff_review` по умолчанию, `MODE=spec_review CHANGE=<slug>`, опционально `BASE=<ref>`), работающая без внешнего `PYTHONPATH`; в скиллах (`dailytelefrog-self-review`, `plan-change`, `run-change`) и `AGENTS.md` команды обновлены на `make fingerprint` и `make approve-protected`.
- [ ] AC-04. Все позитивные и негативные сценарии (`approved_protected.json`, отказ `ALLOW_PROTECTED_PATHS`, `make approve-protected`, `make fingerprint`) покрыты тестами в `quality/tests/test_quality_scripts.py` (с оформленным `approved_tests.json`); `make verify` проходит чисто (без env-переменных!) с кодом `0`.
