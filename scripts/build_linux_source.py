#!/usr/bin/env python3
"""Build a reproducible Linux source release for online deployment."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import os
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_ROOT = "StudyUI-linux-source"
DEFAULT_OUTPUT = ROOT / "dist" / f"{ARCHIVE_ROOT}.tar.gz"


def load_sources():
    spec = importlib.util.spec_from_file_location(
        "studyui_package_sources", Path(__file__).with_name("package_sources.py")
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sources = load_sources()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def add_bytes(archive: tarfile.TarFile, name: str, content: bytes) -> None:
    info = tarfile.TarInfo(f"{ARCHIVE_ROOT}/{name}")
    info.size = len(content)
    info.mode = 0o755 if name.endswith(".sh") else 0o644
    archive.addfile(info, io.BytesIO(content))


def build(output: Path) -> tuple[int, str]:
    files = sources.collect_files()
    payloads = {path.relative_to(sources.ROOT).as_posix(): path.read_bytes() for path in files}
    manifest = {
        "format": 1,
        "distribution": "linux-source",
        "requiresNetworkForInstallation": True,
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in payloads.items()},
    }
    payloads["SOURCE-RELEASE.json"] = (
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    payloads["START-HERE.txt"] = (
        b"StudyUI Linux source release\n\n"
        b"Run inside Linux / WSL 2, in a user-owned directory:\n"
        b"  ./deploy.sh\n\n"
        b"Installation downloads Python dependencies, the pinned ZCode source and Node toolchain.\n"
        b"This is a source release, not an offline runtime bundle.\n"
        b"Use Windows browser + WSL mirrored networking: http://127.0.0.1:8030\n"
        b"See docs/linux-deployment.md for configuration and data locations.\n"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=output.name + ".", dir=output.parent)
    temporary = Path(temporary_name)
    try:
        with (
            os.fdopen(fd, "wb") as raw,
            gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed,
            tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive,
        ):
            for name, content in sorted(payloads.items()):
                add_bytes(archive, name, content)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    digest = sha256(output)
    output.with_name(output.name + ".sha256").write_text(
        f"{digest}  {output.name}\n", encoding="ascii", newline="\n"
    )
    return len(files), digest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    count, digest = build(args.output.resolve())
    print(f"Built {args.output.resolve()} ({count} source files; online installation required)")
    print(f"SHA256 {digest}")


if __name__ == "__main__":
    main()
