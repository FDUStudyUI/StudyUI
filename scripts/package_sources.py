"""Collect redistributable StudyUI sources, excluding user state and credentials."""

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE_FILES = (
    "README.md",
    "LICENSE",
    ".python-version",
    "deploy.sh",
    "start_demo.sh",
)
INCLUDE_DIRS = ("docs", "demo_datasets", "dsh-plugins", "scripts", "materials-quality")
SKIP_DIRS = {
    ".git",
    ".idea",
    ".vscode",
    ".demo-venv",
    ".demo-runtime",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "__pycache__",
    "artifacts",
    "build",
    "dist",
    "node_modules",
    "uploads",
    "workflows",
    "StudyUI_outputs",
    ".superpowers",
    ".venv",
    ".build-venv",
    "runtime",
}
SKIP_SUFFIXES = {".pyc", ".pyo"}
FORBIDDEN_SUFFIXES = {
    ".db",
    ".db-shm",
    ".db-wal",
    ".sqlite",
    ".sqlite3",
    ".log",
    ".tmp",
    ".bak",
    ".backup",
    ".pem",
    ".key",
    ".p12",
    ".env",
}
FORBIDDEN_NAMES = {".env", "credentials.json", "workspace.json", "workspace.json.lock"}
# The SQL import example is source data, not a user/session database.
FIXTURE_HASHES = {
    "materials-quality/examples/science/io/fixtures/samples.sqlite": (
        "6f7fc2a4ac1a45e2b10cd99354b2d9bdd5aae7c576722ef084ab347d7df0fe87"
    ),
}


def _skip(path: Path) -> bool:
    relative = path.relative_to(ROOT)
    if any(part in SKIP_DIRS for part in relative.parts):
        return True
    if path.is_symlink():
        raise ValueError(f"Source release must not follow a symlink: {relative.as_posix()}")
    fixture_hash = FIXTURE_HASHES.get(relative.as_posix())
    if fixture_hash and hashlib.sha256(path.read_bytes()).hexdigest() == fixture_hash:
        return False
    if path.name.casefold() in FORBIDDEN_NAMES or path.suffix.casefold() in FORBIDDEN_SUFFIXES:
        raise ValueError(f"Forbidden distribution file: {relative.as_posix()}")
    return path.suffix.casefold() in SKIP_SUFFIXES


def collect_files() -> list[Path]:
    files: dict[str, Path] = {}
    for relative in INCLUDE_FILES:
        path = ROOT / relative
        if not path.is_file():
            raise FileNotFoundError(f"Distribution input is missing: {relative}")
        if not _skip(path):
            files[relative] = path
    for relative in INCLUDE_DIRS:
        directory = ROOT / relative
        if not directory.is_dir():
            raise FileNotFoundError(f"Distribution directory is missing: {relative}")
        for path in directory.rglob("*"):
            if path.is_file() and not _skip(path):
                files[path.relative_to(ROOT).as_posix()] = path
    if not files:
        raise ValueError("Distribution archive would be empty")
    return [files[key] for key in sorted(files)]
