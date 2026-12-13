from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FLOWS = sorted((ROOT / "examples/science_flows").glob("[0-9][0-9]-*.json"))


@pytest.mark.parametrize("path", FLOWS, ids=lambda path: path.stem)
def test_committed_native_flow_wiring_sources_truth_and_artifacts(path):
    from scripts.build_science_examples import verify_flow

    result = verify_flow(path)
    assert result["operations"]
    assert result["edges"] >= len(result["operations"])
    assert result["artifacts_read_back"]


def test_gallery_covers_every_new_node():
    import json

    from materials_quality.science.catalog import MERGED_STATISTICS, entries

    assert len(FLOWS) == 9
    classes = {e["class_name"]: e["key"] for e in entries()}
    found = set()
    for path in [*FLOWS, *(ROOT / "examples/paper_flows").glob("*.json")]:
        data = json.loads(path.read_text(encoding="utf-8"))
        found.update(
            classes[n["data"]["type"]] for n in data["data"]["nodes"] if n["data"]["type"] in classes
        )
    # The merged 统计 node replaces its per-method predecessors in the gallery.
    assert found == {e["key"] for e in entries()} - MERGED_STATISTICS


def test_flow_serialization_is_byte_stable_across_hash_seeds():
    # lfx traverses the graph in an order that depends on the process string
    # hash, so an in-process double build cannot catch a missing canonical
    # sort; rebuild in a subprocess with a different PYTHONHASHSEED instead.
    import os
    import subprocess
    import sys

    snippet = (
        "import json, sys\n"
        f"sys.path.insert(0, r'{ROOT}')\n"
        "from scripts.build_science_examples import table_flow\n"
        "print(json.dumps(table_flow().dump(), sort_keys=True))\n"
    )
    outputs = []
    for seed in ("0", "1"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        proc = subprocess.run(
            [sys.executable, "-c", snippet],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.append(proc.stdout)
    assert outputs[0] == outputs[1]
