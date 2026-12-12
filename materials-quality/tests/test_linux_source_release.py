"""A release contains executable sources and explicit online-install metadata."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def builder(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("source_release", ROOT / "scripts/build_linux_source.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / "source"
    source.mkdir()
    for name in module.sources.INCLUDE_FILES:
        (source / name).write_text("#!/bin/sh\ntrue\n" if name.endswith(".sh") else name)
    for name in module.sources.INCLUDE_DIRS:
        (source / name).mkdir()
    (source / "scripts/setup_zcode.py").write_text("print('kernel')\n")
    (source / "materials-quality/example.csv").write_text("strain,stress\n0,0\n")
    monkeypatch.setattr(module.sources, "ROOT", source)
    return module


def test_release_reproducible_and_extractable(builder, tmp_path):
    first = tmp_path / "a.tar.gz"
    second = tmp_path / "b.tar.gz"
    count, digest = builder.build(first)
    assert builder.build(second) == (count, digest)
    assert first.read_bytes() == second.read_bytes()
    assert digest == hashlib.sha256(first.read_bytes()).hexdigest()
    assert first.with_name("a.tar.gz.sha256").read_text() == f"{digest}  a.tar.gz\n"
    with tarfile.open(first) as archive:
        names = archive.getnames()
        assert all(name.startswith("StudyUI-linux-source/") for name in names)
        assert all(".." not in Path(name).parts for name in names)
        assert archive.getmember("StudyUI-linux-source/deploy.sh").mode == 0o755
        manifest = json.load(archive.extractfile("StudyUI-linux-source/SOURCE-RELEASE.json"))
        assert manifest["requiresNetworkForInstallation"] is True
        assert manifest["distribution"] == "linux-source"
        for name, expected in manifest["files"].items():
            content = archive.extractfile("StudyUI-linux-source/" + name).read()
            assert hashlib.sha256(content).hexdigest() == expected


def test_release_excludes_user_runtime_and_does_not_modify_it(builder, tmp_path):
    runtime = builder.sources.ROOT / "materials-quality/.demo-runtime"
    runtime.mkdir()
    secret = runtime / "credentials.json"
    secret.write_text('{"token":"private-test-value"}')
    builder.build(tmp_path / "release.tar.gz")
    with tarfile.open(tmp_path / "release.tar.gz") as archive:
        assert not any(".demo-runtime" in name for name in archive.getnames())
    assert secret.read_text() == '{"token":"private-test-value"}'


def test_release_rejects_external_file_symlink(builder, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("must not distribute")
    link = builder.sources.ROOT / "docs/external.md"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Host does not permit file symlinks")
    with pytest.raises(ValueError, match="symlink"):
        builder.build(tmp_path / "release.tar.gz")


def test_removed_native_windows_entrypoints():
    assert not (ROOT / "start_demo.bat").exists()
    assert not (ROOT / "scripts/build_portable.py").exists()
    assert not (ROOT / "scripts/build_portable_linux.py").exists()


def test_only_known_sql_fixture_is_allowed(builder, tmp_path):
    relative = "materials-quality/examples/science/io/fixtures/samples.sqlite"
    fixture = builder.sources.ROOT / relative
    fixture.parent.mkdir(parents=True)
    fixture.write_bytes((ROOT / relative).read_bytes())
    assert fixture in builder.sources.collect_files()
    fixture.write_bytes(b"unreviewed database")
    with pytest.raises(ValueError, match="Forbidden"):
        builder.sources.collect_files()
