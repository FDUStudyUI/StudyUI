#!/bin/sh
# StudyUI one-command Linux/macOS setup, inspired by MatOS's deploy.sh.
# Usage:
#   ./deploy.sh init    interactive model/port/workspace configuration
#   ./deploy.sh check   read-only environment check
#   ./deploy.sh         install if needed, configure if needed, then start
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

usage() {
    cat <<'EOF'
StudyUI deploy

  ./deploy.sh init    configure model, ports, workspace and permission
  ./deploy.sh check   check prerequisites without installing or starting
  ./deploy.sh         install/configure if needed, then start StudyUI

The launcher creates only .demo-venv in this checkout and runtime data in the
per-user StudyUI directory. It does not require root.
EOF
}

if [ "$(id -u 2>/dev/null || echo 1)" = "0" ]; then
    echo "Do not run deploy.sh as root; .demo-venv and runtime data would be root-owned." >&2
    exit 2
fi

# A portable bundle already contains its Python and Node runtime.
if [ -x "$ROOT/runtime/python/bin/python3.10" ]; then
    exec sh "$ROOT/start_demo.sh" "$@"
fi

check_python() {
    "$1" -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 10) else 1)' 2>/dev/null
}

ensure_python() {
    if [ -n "${STUDYUI_PYTHON:-}" ] && command -v "$STUDYUI_PYTHON" >/dev/null 2>&1 \
        && check_python "$STUDYUI_PYTHON"; then
        export STUDYUI_PYTHON
        return 0
    fi
    if command -v python3.10 >/dev/null 2>&1 && check_python python3.10; then
        STUDYUI_PYTHON=$(command -v python3.10)
        export STUDYUI_PYTHON
        return 0
    fi

    if command -v uv >/dev/null 2>&1; then
        uv python install 3.10
        STUDYUI_PYTHON=$(uv python find 3.10)
        export STUDYUI_PYTHON
        return 0
    fi

    echo "Python 3.10 was not found." >&2
    echo "StudyUI can provision it with uv. uv installs under your home directory; no sudo is used." >&2
    printf "Install uv and Python 3.10 now? [Y/n] "
    read -r answer || answer=n
    case "$answer" in
        ""|y|Y|yes|YES) ;;
        *) echo "Aborted. Install Python 3.10 or uv, then rerun." >&2; exit 2 ;;
    esac
    if ! command -v curl >/dev/null 2>&1; then
        echo "curl is required to install uv." >&2
        exit 2
    fi
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
    uv python install 3.10
    STUDYUI_PYTHON=$(uv python find 3.10)
    export STUDYUI_PYTHON
}

ensure_environment() {
    if [ ! -x "$ROOT/.demo-venv/bin/python" ]; then
        echo "First setup: creating .demo-venv and installing dependencies…"
    else
        echo "Verifying the existing .demo-venv and DSH runtime…"
    fi
    sh "$ROOT/start_demo.sh" --setup-only
}

settings_file() {
    if [ -n "${STUDYUI_RUNTIME_ROOT:-}" ]; then
        printf '%s\n' "$STUDYUI_RUNTIME_ROOT/studyui-settings.json"
    elif [ -f "$ROOT/.demo-runtime/studyui-settings.json" ]; then
        printf '%s\n' "$ROOT/.demo-runtime/studyui-settings.json"
    else
        printf '%s\n' "$HOME/.local/state/studyui/runtime/studyui-settings.json"
    fi
}

case "${1:-}" in
    -h|--help|help)
        usage
        exit 0
        ;;
    init|configure)
        ensure_python
        ensure_environment
        exec sh "$ROOT/start_demo.sh" --init
        ;;
    check)
        ensure_python
        exec sh "$ROOT/start_demo.sh" --check
        ;;
    "")
        ensure_python
        ensure_environment
        if [ ! -f "$(settings_file)" ]; then
            echo "No model configuration yet; starting the configuration guide."
            sh "$ROOT/start_demo.sh" --init
        fi
        exec sh "$ROOT/start_demo.sh"
        ;;
    *)
        echo "Unknown command: $1" >&2
        usage >&2
        exit 2
        ;;
esac
