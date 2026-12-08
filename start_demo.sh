#!/bin/sh
set -eu
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

# Headless Linux has no SecretService; the setup wizard may have written the
# model key to a mode-600 env file instead of the OS keyring.
STUDYUI_ENV_FILE="${STUDYUI_ENV_FILE:-${XDG_CONFIG_HOME:-$HOME/.config}/studyui/studyui.env}"
if [ -f "$STUDYUI_ENV_FILE" ]; then
    set -a
    . "$STUDYUI_ENV_FILE"
    set +a
fi

# Linux portable bundle: use the bundled Python and Node before looking at the host.
if [ -x "$SCRIPT_DIR/runtime/python/bin/python3.10" ]; then
    export PATH="$SCRIPT_DIR/runtime/dsh/node/bin:$SCRIPT_DIR/runtime/python/bin:$PATH"
    exec "$SCRIPT_DIR/runtime/python/bin/python3.10" -B "$SCRIPT_DIR/scripts/start_demo.py" --python "$SCRIPT_DIR/runtime/python/bin/python3.10" --web "$@"
fi

check_python() {
    "$1" -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 10) else 1)' 2>/dev/null
}

pick_python() {
    if [ -n "${STUDYUI_PYTHON:-}" ] && command -v "$STUDYUI_PYTHON" >/dev/null 2>&1; then
        if check_python "$STUDYUI_PYTHON"; then
            command -v "$STUDYUI_PYTHON"
            return 0
        fi
    fi
    if command -v python3.10 >/dev/null 2>&1 && check_python python3.10; then
        command -v python3.10
        return 0
    fi
    if command -v python3 >/dev/null 2>&1 && check_python python3; then
        command -v python3
        return 0
    fi
    return 1
}

if [ "$(id -u 2>/dev/null || echo 1)" = "0" ]; then
    echo "warning: running the launcher as root; .demo-venv will be root-owned." >&2
    echo "         Prefer a user-writable checkout and run without sudo." >&2
fi

if BOOTSTRAP_PYTHON=$(pick_python); then
    :
else
    echo "Python 3.10 was not found. Install it first:" >&2
    case "$(uname -s 2>/dev/null || echo unknown)" in
        Darwin)
            echo "  macOS: brew install python@3.10" >&2
            echo "  or use the universal2 installer from https://www.python.org/downloads/" >&2
            ;;
        Linux)
            echo "  Ubuntu 22.04: sudo apt update && sudo apt install python3.10 python3.10-venv" >&2
            echo "  Ubuntu 24.04+: python3.10 is not in the default repos; use deadsnakes, pyenv, or uv:" >&2
            echo "    uv python install 3.10" >&2
            echo '    export STUDYUI_PYTHON="$(uv python find 3.10)"' >&2
            echo "  Fedora/RHEL: sudo dnf install python3.10" >&2
            echo "  or: pyenv install 3.10.22 && pyenv local 3.10.22" >&2
            ;;
        *)
            echo "  Install Python 3.10 and put it on PATH, or set STUDYUI_PYTHON." >&2
            ;;
    esac
    echo "Do not use sudo for the launcher unless the checkout is root-owned;" >&2
    echo "the virtual environment must be writable by the user running StudyUI." >&2
    exit 2
fi

export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
exec "$BOOTSTRAP_PYTHON" -B "$SCRIPT_DIR/scripts/start_demo.py" --web "$@"
