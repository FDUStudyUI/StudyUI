#!/bin/sh
# StudyUI one-command deployment. Usage and troubleshooting: docs/demo-launcher.md
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ "$(uname -s)" != "Linux" ]; then
    echo "StudyUI runs on Linux / WSL 2. Open your WSL terminal and run ./deploy.sh there." >&2
    exit 2
fi
if [ -d "$HOME/.local/bin" ]; then
    PATH="$HOME/.local/bin:$PATH"
    export PATH
fi

if [ "$(id -u 2>/dev/null || echo 1)" = "0" ]; then
    echo "Do not run deploy.sh as root; .demo-venv and runtime data would be root-owned." >&2
    exit 2
fi

if ! command -v python3 >/dev/null 2>&1 ||
    ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    echo "Python 3.9+ (python3) is required to run the deployment controller." >&2
    echo "Install the distribution's python3 package, then run ./deploy.sh again." >&2
    exit 2
fi

exec python3 "$ROOT/scripts/studyui_deploy.py" "$@"
