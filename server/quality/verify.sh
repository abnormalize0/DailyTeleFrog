#!/usr/bin/env bash
# Единая детерминированная команда Quality Gate для DailyTeleFrog (server/).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${SERVER_DIR}"

if [[ -x "${SERVER_DIR}/.venv/bin/python" ]]; then
    PYTHON_BIN="${SERVER_DIR}/.venv/bin/python"
else
    PYTHON_BIN="python3"
fi

# Проверяем, что dev-инструменты установлены в выбранном окружении.
for mod in black ruff mypy vulture importlinter pytest; do
    if ! "${PYTHON_BIN}" -c "import ${mod}" >/dev/null 2>&1; then
        echo "Ошибка: не найден модуль '${mod}' в ${PYTHON_BIN}." >&2
        echo "Установите dev-зависимости командой: make setup-dev" >&2
        exit 1
    fi
done

export PYTHONPATH="${SERVER_DIR}"

echo "==> [1/3] Guard: проверка защиты конфигов, правил и существующих тестов"
"${PYTHON_BIN}" quality/guard.py "$@"

echo "==> [2/3] Тесты Quality Gate и синхронности API: quality/tests, test_api_info.py, test_openapi.py"
PYTHONPATH="${SERVER_DIR}:${SERVER_DIR}/quality" "${PYTHON_BIN}" -m pytest quality/tests src/api/tests/test_api_info.py src/api/tests/test_openapi.py -q

echo "==> [3/3] Quality Gate: black, ruff, mypy, import-linter, vulture, циклы и тесты маршрутов"
"${PYTHON_BIN}" quality/quality_gate.py
