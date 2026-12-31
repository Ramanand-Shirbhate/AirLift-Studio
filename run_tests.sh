#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

FULL=0
HIL=0
HIL_ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --full) FULL=1; shift ;;
        --hil)
            HIL=1
            shift
            HIL_ARGS=("$@")
            break
            ;;
        -h|--help)
            echo "Usage: ./run_tests.sh [--full | --hil [hil_runner args...]]"
            echo "  (default)  Run py_compile + security, version hierarchy, wrapper matrix, and virtual ESP32 tests"
            echo "  --full     Also run tests/test_compile_matrix.py with arduino-cli"
            echo "  --hil ...  Run hands-free hardware-in-the-loop ESP32 tests (tests/hil_runner.py)"
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 1
            ;;
    esac
done

pick_python() {
    local candidates=()
    if [[ -n "${VIRTUAL_ENV:-}" && -x "${VIRTUAL_ENV}/bin/python" ]]; then
        candidates+=("${VIRTUAL_ENV}/bin/python")
    fi
    [[ -x "$ROOT/venv/bin/python" ]] && candidates+=("$ROOT/venv/bin/python")
    [[ -x "$HOME/.local/share/AirLiftStudio/app/venv/bin/python" ]] && candidates+=("$HOME/.local/share/AirLiftStudio/app/venv/bin/python")
    command -v python3 >/dev/null 2>&1 && candidates+=("$(command -v python3)")

    for py in "${candidates[@]}"; do
        if "$py" -c "import flask, dotenv, requests, cryptography" >/dev/null 2>&1; then
            echo "$py"
            return 0
        fi
    done
    if [[ ${#candidates[@]} -gt 0 ]]; then
        echo "${candidates[0]}"
        return 0
    fi
    echo "python3"
}

PYTHON_BIN="$(pick_python)"
echo "[*] Using Python: $PYTHON_BIN"

if [[ "$HIL" -eq 1 ]]; then
    echo "[*] Launching HIL runner..."
    exec "$PYTHON_BIN" "$ROOT/tests/hil_runner.py" "${HIL_ARGS[@]}"
fi

echo "[*] Checking Python syntax..."
"$PYTHON_BIN" -W error::SyntaxWarning -m py_compile app.py AirLift-Installer.py backend/*.py backend/routes/*.py

TMP_DATA="$(mktemp -d "${TMPDIR:-/tmp}/airlift_tests_XXXXXX")"
trap 'rm -rf "$TMP_DATA"' EXIT
export AIRLIFT_DATA_DIR="$TMP_DATA"

SUITES=(
    "tests/test_security_and_transfer.py"
    "tests/test_version_hierarchy.py"
    "tests/test_wrapper_matrix.py"
    "tests/test_virtual_esp32.py"
)

if [[ "$FULL" -eq 1 ]]; then
    SUITES+=("tests/test_compile_matrix.py")
fi

for suite in "${SUITES[@]}"; do
    echo "[*] Running $suite..."
    "$PYTHON_BIN" -m unittest "$suite" -v
done

echo "[+] All requested test suites passed."
