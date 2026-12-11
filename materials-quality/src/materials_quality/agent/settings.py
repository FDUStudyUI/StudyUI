"""Atomic application settings; kernel permissions are not stored here."""

import json
import os
import tempfile
from pathlib import Path

from filelock import FileLock


class SettingsStore:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = FileLock(str(self.path) + ".lock", timeout=10)

    def _read(self):
        if not self.path.exists():
            return {"version": 1, "models": {}}
        value = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("StudyUI settings file must contain a JSON object")
        value.setdefault("version", 1)
        value.setdefault("models", {})
        return value

    def _write(self, value):
        raw = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
        with tempfile.NamedTemporaryFile(
            dir=self.path.parent, prefix=".settings-", suffix=".tmp", delete=False
        ) as out:
            tmp = out.name
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def snapshot(self):
        with self.lock:
            return self._read()
