---
id: 0156
title: Исправить учёт staged-изменений при --base и не-ASCII путей в quality/guard
areas: [quality, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-015, AUD-20261221-0456784-017]
---

# 0156. Исправить учёт staged-изменений при `--base` и не-ASCII путей в `quality/guard`

## Цель

Устранить два дефекта получения diff и путей в `quality/guard_git.py` / `guard.py` / `guard_checks.py`: пропуск staged-only правок в режиме `--base <ref>` и потерю проверок для файлов с не-ASCII именами из-за `core.quotepath=true`.

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-015`, `AUD-20261221-0456784-017`.

1. (`AUD-20261221-0456784-015`) В `quality/guard_git.py:68-78,103`, `quality/guard.py:113-118`, `quality/guard_checks.py:165-169` при передаче `--base <ref>` не выполняется `--cached` и не читается staged-версия `:path`. Воспроизведено E1: при `git status: MM server/pyproject.toml` (правка в индексе, working tree откачен к `HEAD`) `find_guard_violations(..., None)` блокирует правку, а `find_guard_violations(..., "HEAD")` возвращает `[]`.
2. (`AUD-20261221-0456784-017`) `quality/guard_git.py:13-26` (`run_git`) не передаёт `-c core.quotepath=false`. Git выводит не-ASCII пути в восьмеричном экранировании (`"server/tests/routes/test_\321\202..."`), `to_server_rel` оставляет экранирование как есть, `target.is_file()` возвращает `False`, и проверки `skip`/моков/`# noqa` молча пропускаются (воспроизведено E1 на `test_тест.py` → `[]`).

## Инварианты

- Режим `guard.py --base <ref>` проверяет и working tree, и staged-индекс (`--cached` / `:path`) так же строго, как режим по умолчанию.
- Все пути git (включая не-ASCII имена файлов) декодируются без восьмеричного экранирования и проходят полный набор проверок `guard.py`.

## Первопричина

- Проверки `--cached` и `:path` добавили только в ветку `base_ref is None`.
- В `run_git` не был задан `-c core.quotepath=false`.

## Область изменений

- `quality/guard_git.py` (`run_git`, `collect_diff_cmds`, `read_candidate_sources`, `to_server_rel`).
- `quality/guard.py` (`inspect_test_diff`).
- `quality/guard_checks.py` (`check_diff_suppressions`).
- `quality/tests/test_quality_scripts.py` (тесты для обоих сценариев).

## Ограничения

- Правка `quality/*` требует явного согласования `ALLOW_PROTECTED_PATHS`.
- Соблюдать ADR `0019` §1.1.4 (не добавлять новые отдельные AST-чекеры).

## Критерии приёмки

- [x] AC-01 (AUD-20261221-0456784-015). В режиме `--base <ref>` staged-only правка защищённого файла (`pyproject.toml`), добавление `# noqa`/`# type: ignore`, `skip`/`xfail` или внутреннего мока в индексе (при чистом working tree) гарантированно блокируется `find_guard_violations`.
- [x] AC-02 (AUD-20261221-0456784-017). `run_git` использует `-c core.quotepath=false`; неотслеживаемые и staged файлы с не-ASCII именем (например `tests/routes/test_тест.py`), содержащие `@pytest.mark.skip`, `# noqa` или внутренний мок, гарантированно блокируются.

## Проверочные сценарии

- AC-01. Во временном git-репо (unit-тест в `quality/tests/test_quality_scripts.py`): изменить `server/pyproject.toml`, `server/src/app.py` (`# noqa`), `server/tests/routes/test_demo.py` (`@pytest.mark.skip`), выполнить `git add` + `git restore --worktree --source=HEAD`, убедиться, что `find_guard_violations(root, "server/", "HEAD")` ловит все нарушения.
- AC-02. Во временном git-репо: создать untracked и staged `server/tests/routes/test_тест.py` с `@pytest.mark.skip` и `# noqa`, убедиться, что `find_guard_violations` фиксирует оба нарушения.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`).

## Итог

- **Ветка** — `issue-0156-fix-guard-base-staged-and-quotepath`.
- **Что сделано** — по согласованию `ALLOW_PROTECTED_PATHS`:
  - в `quality/guard_git.py` в `run_git` добавлены `-c core.quotepath=false` и `encoding="utf-8"`; из `collect_diff_cmds` и `read_candidate_sources` убрана особая ветка `base_ref`, чтобы режим `--base <ref>` всегда проверял и `--cached ref`, и `ref`, и `:path`;
  - в `quality/guard.py` (`inspect_test_diff`, `_check_new_test_skips`, `_check_test_entry`) унифицирована проверка `--cached ref` и `ref` относительно `resolve_diff_ref(repo_root, base_ref)` и чтение `:path`;
  - в `quality/guard_checks.py` (`check_outside_server_changes`, `check_diff_suppressions`, `check_mock_theater`) убран обход `--cached`/`:path` при переданном `base_ref`;
  - в `quality/install-hooks.sh` (смежное место) добавлен `-c core.quotepath=false` в `git diff --cached --name-only`, чтобы pre-commit хук срабатывал на staged-файлах `server/` с не-ASCII именем;
  - в `quality/tests/test_quality_scripts.py` добавлены 3 unit-теста: `test_guard_base_ref_blocks_staged_only_changes_with_clean_worktree`, `test_guard_blocks_non_ascii_untracked_and_staged_files` и `test_install_hooks_pre_commit_triggers_on_non_ascii_server_path`.
- **Причины и решения** — ранее проверки `--cached` и `git show :path` выполнялись только при `base_ref is None`, хотя `resolve_diff_ref` уже возвращает `base_ref` при его наличии; унификация по `ref` убрала дублирующее ветвление и закрыла пропуск staged-only правок (в том числе вне `server/` и при удалённом из working tree файле). Отсутствие `-c core.quotepath=false` заставляло git возвращать восьмерично экранированные пути для не-ASCII имён, из-за чего `target.is_file()` и `git show :path` не находили файл; фиксация `-c core.quotepath=false` + `encoding="utf-8"` закрывает оба дефекта без добавления новых AST-чекеров (`decisions/0019` §1.1.4).

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (`AUD-20261221-0456784-015`) | `quality/tests/test_quality_scripts.py::test_guard_base_ref_blocks_staged_only_changes_with_clean_worktree` (Red: `AssertionError: []` → Green: `PASSED`; проверены чистая граница `[]`, staged-only `pyproject.toml`, `# noqa`/`# type: ignore` в `src/app.py`, `@pytest.mark.skip` + правка строки в `test_demo.py`, внутренний мок в `test_staged_mock.py` при чистом и удалённом working tree, `client/app.ts`) | PASS |
| AC-02 (`AUD-20261221-0456784-017`) | `quality/tests/test_quality_scripts.py::test_guard_blocks_non_ascii_untracked_and_staged_files` (Red: `AssertionError: (None, [])` → Green: `PASSED`; явный `core.quotepath=true`, чистый `test_чистый.py` → `[]`, untracked и staged-only `test_тест.py` с `@pytest.mark.skip`, `# noqa` и внутренним моком при `base_ref in (None, "HEAD")`, `client/тест.ts`), `test_install_hooks_pre_commit_triggers_on_non_ascii_server_path` (Red: `FileNotFoundError` → Green: `PASSED`), `make verify` (`GUARD PASSED`, `90 passed`, `QUALITY GATE PASSED`), `make test` (`902 passed` unit + `159 passed` e2e) | PASS |

**Проверенные аналогичные места** — все вызовы `git` в `quality/guard.py`, `quality/guard_checks.py` и `quality/guard_git.py` (включая `ls-files`, `show :path`, `diff`, `rev-parse`) проходят через `run_git`; `quality/install-hooks.sh:43` исправлен на `git -c core.quotepath=false diff --cached --name-only` (в строках 24 и 42 только `rev-parse --show-toplevel`, на который `quotepath` не влияет); в `quality_checks.py`, `audit_prep.py`, `cycle_check.py`, `quality_gate.py` прямых вызовов `git` нет; все вызовы `collect_diff_cmds`, `read_candidate_sources`, `check_mock_theater` и `_check_new_test_skips` синхронизированы.
