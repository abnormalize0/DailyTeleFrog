---
id: 0060
title: Запретить игнорирование возвращаемого результата wait_for_* в тестах
areas: [tests, quality]
date: 2026-12-02
---

# 0060. Запретить игнорирование возвращаемого результата `wait_for_*` в тестах

## Проблема
`collect_weak_test_findings` в `quality/weak_test_checks.py` гарантирует, что хелперы `wait_for_*(..., stop_when=...)` возвращают явный `bool`, а не `None`, но на стороне вызывающего кода голый вызов `ast.Expr(ast.Call(...))` (как в [tests/routes/test_concurrency.py](../tests/routes/test_concurrency.py#L444) для второго потока в `_run_ordered_race`) всё равно молча отбрасывает возвращённый `bool`.

## Что нужно сделать
1. В `tests/routes/test_concurrency.py` явно обработать (или зафиксировать ожидаемое поведение для второго потока через явную переменную/проверку) вызов `_wait_for_processlist(...)` в `_run_ordered_race` (с согласованием `ALLOW_TEST_CHANGES_PATHS`).
2. В `quality/weak_test_checks.py` добавить AST-проверку, запрещающую голые вызовы `ast.Expr(ast.Call(...))` для функций `wait_for_*` / `_wait_for_*` с аргументом `stop_when`, и покрыть её тестом в `quality/tests/test_quality_scripts.py`.

## Готово, когда
- В `tests/routes/test_concurrency.py` результат `_wait_for_processlist` не отбрасывается молча.
- `quality/weak_test_checks.py` блокирует голые вызовы `wait_for_*(..., stop_when=...)`.
- `make verify` и полный `make test` проходят без ошибок.


## Итог: WontFix — самописные AST-чекеры `weak_test_checks.py` удалены в рамках упрощения `quality/`
