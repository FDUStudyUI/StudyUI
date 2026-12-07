#!/bin/sh
set -eu
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

pick_python() {
    if command -v python3.10 >/dev/null 2>&1; then
        command -v python3.10
        return 0
    fi
    if command -v python3 >/dev/null 2>&1; then
        if python3 -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 10) else 1)' 2>/dev/null; then
            command -v python3
            return 0
        fi
    fi
    return 1
}

if BOOTSTRAP_PYTHON=$(pick_python); then
    :
else
    echo "Python 3.10 was not found. Install it first:" >&2
    echo "  macOS (Apple Silicon or Intel): brew install python@3.10" >&2
    echo "  or use the macOS universal2 installer from https://www.python.org/downloads/" >&2
    exit 2
fi

export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
exec "$BOOTSTRAP_PYTHON" -B "$SCRIPT_DIR/scripts/start_demo.py" --web "$@"
