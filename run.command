#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

find_python() {
    local candidates=(
        "/opt/homebrew/bin/python3.13"
        "/opt/homebrew/bin/python3.12"
        "/opt/homebrew/bin/python3.11"
        "/opt/homebrew/bin/python3.10"
        "/opt/homebrew/bin/python3"
        "/usr/local/bin/python3"
        "$(command -v python3 2>/dev/null || true)"
    )
    for py in "${candidates[@]}"; do
        if [[ -n "$py" && -x "$py" ]]; then
            if "$py" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
                echo "$py"
                return 0
            fi
        fi
    done
    return 1
}

if [[ ! -x "$SCRIPT_DIR/.venv/bin/python" ]]; then
    echo "=================================================="
    echo "  ReelVault - First-Time macOS Setup"
    echo "=================================================="
    echo
    PYTHON_BIN="$(find_python || true)"
    if [[ -z "$PYTHON_BIN" ]]; then
        echo "[ERROR] Python 3.10+ was not found."
        echo "Install it via Homebrew:  brew install python@3.12"
        echo "Or download from:         https://www.python.org/downloads/"
        echo
        read -rp "Press Enter to close..."
        exit 1
    fi

    echo "[1/2] Creating virtual environment in .venv using $PYTHON_BIN ..."
    "$PYTHON_BIN" -m venv "$SCRIPT_DIR/.venv"

    echo "[2/2] Installing dependencies from requirements.txt ..."
    "$SCRIPT_DIR/.venv/bin/python" -m pip install --upgrade pip
    "$SCRIPT_DIR/.venv/bin/python" -m pip install -r "$SCRIPT_DIR/requirements.txt"
    echo
fi

echo "Launching ReelVault..."
exec "$SCRIPT_DIR/.venv/bin/python" "$SCRIPT_DIR/main.py" "$@"
