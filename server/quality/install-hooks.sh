#!/usr/bin/env bash
# Устанавливает git pre-commit hook в корень репозитория, запускающий server/quality/verify.sh
# при наличии staged-изменений в server/.
set -euo pipefail

FORCE=false
for arg in "$@"; do
    case "${arg}" in
        --force) FORCE=true ;;
        -h|--help)
            echo "Использование: $0 [--force]"
            exit 0
            ;;
        *)
            echo "Неизвестный аргумент: ${arg}" >&2
            echo "Использование: $0 [--force]" >&2
            exit 1
            ;;
    esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(git -C "${SERVER_DIR}" rev-parse --show-toplevel)"
HOOK_PATH="${REPO_ROOT}/.git/hooks/pre-commit"
MARKER="# dailytelefrog-server-verify-hook"

if [[ -e "${HOOK_PATH}" ]] && ! grep -qF "${MARKER}" "${HOOK_PATH}"; then
    if [[ "${FORCE}" != "true" ]]; then
        echo "В ${HOOK_PATH} уже существует другой pre-commit хук." >&2
        echo "Перезапустите с --force, чтобы заменить его, или добавьте вызов server/quality/verify.sh вручную." >&2
        exit 1
    fi
fi

mkdir -p "$(dirname "${HOOK_PATH}")"
cat > "${HOOK_PATH}" <<'EOF'
#!/usr/bin/env bash
# dailytelefrog-server-verify-hook
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
if git -c core.quotepath=false diff --cached --name-only | grep -q '^server/'; then
    "${REPO_ROOT}/server/quality/verify.sh"
fi
EOF

chmod +x "${HOOK_PATH}"
echo "Pre-commit хук установлен: ${HOOK_PATH}"
