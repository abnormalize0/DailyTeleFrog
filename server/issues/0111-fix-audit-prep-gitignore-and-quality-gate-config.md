---
id: 0111
title: Починить audit_prep.py (-r и requirements-base.txt), .gitignore (venv/), import-linter и install-hooks.sh
areas: [infra, quality, deploy]
date: 2026-12-14
---

# 0111. Починить `audit_prep.py`, `.gitignore` (`venv/`), `import-linter` и `install-hooks.sh`

## Задача
Устранить подтверждённые дефекты конфигурации Quality Gate и окружения: ложные срабатывания и пропуск `requirements-base.txt` в `quality/audit_prep.py`, отсутствие `/venv` в `.gitignore` (ломает `make verify` при следовании `README.md`/`docs/dev-commands.md`), асимметрию контрактов `import-linter` в `pyproject.toml` и несовместимость `quality/install-hooks.sh` с git worktree / `core.hooksPath`.

## Что известно
- **`quality/audit_prep.py:116-145` (`_collect_unused_requirements`, см. также `issues/REJECT_LOG.md:50`):**
  - Цикл перебирает только `("requirements.txt", "requirements-test.txt", "requirements-dev.txt")` и полностью пропускает `deployment/requirements-base.txt`, куда в `0105` вынесены все 5 pure-Python runtime-зависимостей (`Flask`, `Flask-Cors`, `SQLAlchemy`, `pydantic`, `gunicorn`).
  - Парсер строк не пропускает pip-директивы (`-r ...` / `line.startswith("-")`), из-за чего `make audit-prep` выдаёт 3 ложных срабатывания (`-r requirements-base.txt`, `-r requirements-test.txt`) в `quality/.cache/audit_snapshot.md:10-13`.
- **`.gitignore:1-22`:** правило `.*` (`:13`) скрывает только `.venv/`, но `venv/` не игнорируется (при том что `README.md:10`, `docs/dev-commands.md:6` и `.dockerignore:16` используют `venv`). Создание `server/venv/` заставляет `quality/guard_git.py:214` (`git ls-files --others --exclude-standard`) сканировать все `.py`-файлы окружения и ломает `make verify`.
- **`pyproject.toml:100-144` (`[tool.importlinter.contracts]`):** для `src.config`/`src.request_status` и `src.log` запрещены и `flask`, и `werkzeug`, а для `src.db.scheme` (`:118`), `src.db` (`:131`) и `src.backend` (`:143`) запрещён только `flask` (без `werkzeug`, `flask_cors`, `pydantic`).
- **`quality/install-hooks.sh:25,36`:** захардкожен `HOOK_PATH="${REPO_ROOT}/.git/hooks/pre-commit"`, что падает в git worktree (где `.git` — файл) и игнорирует `core.hooksPath`; корректно использовать `git -C "${SERVER_DIR}" rev-parse --git-path hooks/pre-commit`.
- Правка `quality/*`, `pyproject.toml` и `.gitignore` защищена `quality/guard.py` и требует прямого согласования `ALLOW_PROTECTED_PATHS`.

## Готово, когда
- `quality/audit_prep.py` сканирует `requirements-base.txt`, `requirements.txt`, `requirements-test.txt`, `requirements-dev.txt`, корректно пропускает pip-опции (`-r`, `--...`) и покрыт unit-тестами в `quality/tests/test_quality_scripts.py`; `make audit-prep` не выдаёт ложных срабатываний.
- В `.gitignore` добавлен `/venv`.
- В `pyproject.toml` контракты `import-linter` для `src.db.scheme`, `src.db` и `src.backend` дополнительно запрещают `werkzeug`, `flask_cors`, `pydantic`.
- В `quality/install-hooks.sh` путь хука вычисляется через `git -C "${SERVER_DIR}" rev-parse --git-path hooks/pre-commit`.
- `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`) и `make test-unit` проходят.
