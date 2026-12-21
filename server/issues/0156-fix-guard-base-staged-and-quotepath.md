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

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-015`, `AUD-20261221-0456784-017`.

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

- [ ] AC-01 (AUD-20261221-0456784-015). В режиме `--base <ref>` staged-only правка защищённого файла (`pyproject.toml`), добавление `# noqa`/`# type: ignore`, `skip`/`xfail` или внутреннего мока в индексе (при чистом working tree) гарантированно блокируется `find_guard_violations`.
- [ ] AC-02 (AUD-20261221-0456784-017). `run_git` использует `-c core.quotepath=false`; неотслеживаемые и staged файлы с не-ASCII именем (например `tests/routes/test_тест.py`), содержащие `@pytest.mark.skip`, `# noqa` или внутренний мок, гарантированно блокируются.

## Проверочные сценарии

- AC-01. Во временном git-репо (unit-тест в `quality/tests/test_quality_scripts.py`): изменить `server/pyproject.toml`, `server/src/app.py` (`# noqa`), `server/tests/routes/test_demo.py` (`@pytest.mark.skip`), выполнить `git add` + `git restore --worktree --source=HEAD`, убедиться, что `find_guard_violations(root, "server/", "HEAD")` ловит все нарушения.
- AC-02. Во временном git-репо: создать untracked и staged `server/tests/routes/test_тест.py` с `@pytest.mark.skip` и `# noqa`, убедиться, что `find_guard_violations` фиксирует оба нарушения.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`).
