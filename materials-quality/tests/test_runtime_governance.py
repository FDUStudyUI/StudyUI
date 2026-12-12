"""Unit and integration tests for runtime governance modules:

- Append-only WorkflowLedger + cross-restart TaskManager resume
- Runtime GUARD checks across all 5 typical material tasks
- Runtime HUMAN approval gates (suspend & resume)
- Checked Graph Updates (structural DAG cycle, policy, compile triple gate)
- Automatic Scope & Limitations disclosure in reports and replay bundles
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from materials_quality.agent.run_bundle import create_bundle
from materials_quality.science import viz_report
from materials_quality.science.runtime_guards import (
    build_boundary_disclosure,
    evaluate_runtime_guards,
)


def _sample_flow(flow_id: str = "flow-s2") -> dict:
    return {
        "id": flow_id,
        "name": "Sprint2 Test Flow",
        "description": "Two-node flow for ledger and gate tests",
        "folder_id": "proj-1",
        "is_component": False,
        "data": {
            "nodes": [
                {
                    "id": "node_a",
                    "data": {"id": "node_a", "type": "ScienceIoTableImport", "node": {"template": {}}},
                },
                {
                    "id": "node_b",
                    "data": {"id": "node_b", "type": "ScienceMaterialsMechanics", "node": {"template": {}}},
                },
            ],
            "edges": [],
        },
    }


def test_runtime_guards_cover_five_material_tasks_and_block_out_of_scope():
    # 1. Mechanics: valid linear elastic vs. cyclic non-monotonic & negative slope.
    good_mech = pd.DataFrame({"strain": np.linspace(0.0, 0.01, 20), "stress": np.linspace(0.0, 2000.0, 20)})
    assert evaluate_runtime_guards("mechanics", good_mech, config={"fit_range": (0.001, 0.006)}).passed

    cyclic_mech = pd.DataFrame(
        {
            "strain": [0.0, 0.002, 0.004, 0.006, 0.003, 0.005, 0.008],
            "stress": [0, 400, 800, 1200, 600, 1000, 1500],
        }
    )
    rep_cyclic = evaluate_runtime_guards("mechanics", cyclic_mech, config={"fit_range": (0.0, 0.008)})
    assert not rep_cyclic.passed
    assert any(f.code == "MECHANICS_NON_MONOTONIC_ELASTIC_SEGMENT" for f in rep_cyclic.findings)

    neg_mech = pd.DataFrame({"strain": np.linspace(0.0, 0.01, 15), "stress": np.linspace(500.0, 100.0, 15)})
    rep_neg = evaluate_runtime_guards("mechanics", neg_mech, config={"fit_range": (0.001, 0.008)})
    assert not rep_neg.passed
    assert any(f.code == "MECHANICS_NON_POSITIVE_MODULUS" for f in rep_neg.findings)

    # 2. Spectra: valid absorbance peak vs. transmittance valley & non-monotonic axis.
    wn = np.linspace(400.0, 4000.0, 80)
    abs_y = 0.05 + 1.2 * np.exp(-0.5 * ((wn - 1600.0) / 40.0) ** 2)
    assert evaluate_runtime_guards("spectra", pd.DataFrame({"wavenumber": wn, "intensity": abs_y})).passed

    trans_y = 96.0 - 65.0 * np.exp(-0.5 * ((wn - 1600.0) / 40.0) ** 2)
    rep_trans = evaluate_runtime_guards("spectra", pd.DataFrame({"wavenumber": wn, "intensity": trans_y}))
    assert not rep_trans.passed
    assert any(f.code == "SPECTRA_LIKELY_TRANSMITTANCE_VALLEY" for f in rep_trans.findings)

    # 3. XRD: blocks phase ID without reference pattern; allows peak-only with not_verified note.
    rep_xrd_block = evaluate_runtime_guards(
        "xrd",
        pd.DataFrame({"two_theta": [20.0, 30.0, 40.0]}),
        config={"has_reference_pattern": False, "claims_phase_id": True},
    )
    assert not rep_xrd_block.passed
    assert any(f.code == "XRD_PHASE_ID_WITHOUT_REFERENCE" for f in rep_xrd_block.findings)

    rep_xrd_ok = evaluate_runtime_guards(
        "xrd",
        pd.DataFrame({"two_theta": [20.0, 30.0, 40.0]}),
        config={"has_reference_pattern": False, "claims_phase_id": False},
    )
    assert rep_xrd_ok.passed
    assert rep_xrd_ok.not_verified

    # 4. Battery: blocks single-cycle retention extrapolation; warns mixed C-rate.
    rep_bat_single = evaluate_runtime_guards(
        "battery", pd.DataFrame({"cycle": [1, 1, 1], "capacity_mAh": [150, 149, 148]})
    )
    assert not rep_bat_single.passed
    assert any(f.code == "BATTERY_SINGLE_CYCLE_RETENTION_BLOCKED" for f in rep_bat_single.findings)

    rep_bat_mixed = evaluate_runtime_guards(
        "battery",
        pd.DataFrame({"cycle": [1, 2, 3, 4], "c_rate": ["0.5C", "0.5C", "2C", "2C"]}),
        config={"c_rate_col": "c_rate"},
    )
    assert rep_bat_mixed.status == "warn"
    assert any(f.code == "BATTERY_MIXED_CRATE_UNGROUPED" for f in rep_bat_mixed.findings)

    # 5. Thermal: blocks heating+cooling ramp; passes clean ramp.
    rep_th_bad = evaluate_runtime_guards(
        "thermal",
        pd.DataFrame({"temperature_C": [30, 100, 200, 300, 250, 150], "mass_pct": [100, 99, 95, 80, 80, 80]}),
    )
    assert not rep_th_bad.passed
    assert any(f.code == "THERMAL_NON_MONOTONIC_TEMPERATURE" for f in rep_th_bad.findings)

    rep_th_ok = evaluate_runtime_guards(
        "thermal",
        pd.DataFrame({"temperature_C": [30, 100, 200, 300, 400], "mass_pct": [100, 99, 95, 80, 75]}),
        config={"heating_rate": 10.0, "atmosphere": "N2"},
    )
    assert rep_th_ok.passed
    assert not rep_th_ok.not_verified


def test_reports_and_run_bundles_include_scope_and_limitations(tmp_path):
    guard = evaluate_runtime_guards(
        "xrd",
        pd.DataFrame({"two_theta": [20.0, 30.0, 40.0]}),
        config={"has_reference_pattern": False, "claims_phase_id": False},
    )
    html_res = viz_report.build_report(
        pd.DataFrame({"peak_2theta": [26.6]}),
        {"output_dir": str(tmp_path), "format": "html", "filename": "xrd-report.html"},
        {
            "title": "XRD 测试报告",
            "task": "xrd",
            "guard_report": guard.to_dict(),
            "sources": ["sample.xy"],
            "parameters": {"prominence": 0.1},
            "results": {"peak_count": 1},
            "warnings": [],
            "figures": [],
        },
    )
    assert "Scope & Limitations" in html_res.data["sections"]
    html_text = Path(html_res.artifacts[0]).read_text(encoding="utf-8")
    assert "适用范围、未验证前提与技术限制" in html_text
    assert "未关联标准参考谱" in html_text

    md_res = viz_report.build_report(
        pd.DataFrame({"peak_2theta": [26.6]}),
        {"output_dir": str(tmp_path), "format": "markdown", "filename": "xrd-report.md"},
        {
            "title": "XRD 测试报告",
            "boundary_disclosure": build_boundary_disclosure("xrd", guard_report=guard),
            "sources": ["sample.xy"],
            "parameters": {},
            "results": {},
            "warnings": [],
            "figures": [],
        },
    )
    md_text = Path(md_res.artifacts[0]).read_text(encoding="utf-8")
    assert "## Scope & Limitations" in md_text
    assert "### 适用范围" in md_text
    assert "### 未验证前提" in md_text

    # Verify create_bundle writes scope_and_limitations.json for compile_material_protocol shape (no
    # top-level 'task').
    flow = _sample_flow("flow-bundle")
    flow["studyui_protocol"] = {
        "id": "materials.xrd",
        "version": 1,
        "parameters": {"task": "xrd", "prominence": 0.1},
        "assessment": {"checks": []},
    }
    archive = create_bundle(flow, [], tmp_path / "bundles", checkpoints=[])
    with zipfile.ZipFile(archive, "r") as zf:
        names = set(zf.namelist())
        assert "scope_and_limitations.json" in names
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert "scope_and_limitations.json" in manifest["files"]
        scope_doc = json.loads(zf.read("scope_and_limitations.json").decode("utf-8"))
        assert scope_doc["task"] == "xrd"
        assert scope_doc["applicability_scope"]
        assert scope_doc["known_limitations"]

    # Verify build_report infers material task from results[].operation (langflow_adapter
    # export.report shape).
    inferred_res = viz_report.build_report(
        pd.DataFrame({"peak_2theta": [26.6]}),
        {"output_dir": str(tmp_path), "format": "html", "filename": "xrd-inferred.html"},
        {
            "title": "XRD 自动推断限制报告",
            "sources": ["sample.xy"],
            "parameters": {},
            "results": [{"operation": "materials.xrd", "data": {"peak_count": 1}}],
            "warnings": [],
            "figures": [],
        },
    )
    assert "Scope & Limitations" in inferred_res.data["sections"]
    assert "适用范围、未验证前提与技术限制" in Path(inferred_res.artifacts[0]).read_text(encoding="utf-8")


def test_checked_graph_updates_triple_gate(tmp_path):
    from types import SimpleNamespace

    from materials_quality.agent.graph_gate import apply_checked_graph_update
    from materials_quality.agent.workflow_ledger import WorkflowLedger
    from materials_quality.science.catalog import component_class, entries

    # Build a small real catalog with two compatible science components + AI node stub.
    by_name = {item["class_name"]: item["key"] for item in entries()}
    import_node = component_class(by_name["ScienceIoTableImport"])().to_frontend_node()["data"]["node"]
    filter_node = component_class(by_name["SciencePreprocessFilter"])().to_frontend_node()["data"]["node"]
    ai_node_stub = {
        "display_name": "StudyUIAIAnalysis",
        "template": {"input_table": {"type": "table", "input_types": ["DataFrame"], "value": None}},
        "outputs": [{"name": "report", "display_name": "Report", "types": ["Data"]}],
    }
    catalog = {
        "materials_sources": {"ScienceIoTableImport": import_node},
        "materials_preprocessing": {"SciencePreprocessFilter": filter_node},
        "materials_analysis": {"StudyUIAIAnalysis": ai_node_stub},
    }
    empty_flow = {
        "id": "flow-gate",
        "name": "Gate Test",
        "description": "",
        "folder_id": "proj-1",
        "is_component": False,
        "data": {"nodes": [], "edges": []},
    }
    ledger = WorkflowLedger(tmp_path / "workflow_runs")
    ledger.start_run("run-gate", empty_flow)
    perms = SimpleNamespace(authorize=lambda **kwargs: {"allowed": True})

    # 1. Valid DAG passes structural, policy, and compile gates.
    ok_res = apply_checked_graph_update(
        empty_flow,
        [
            {"op": "add_node", "node_id": "raw", "component_type": "ScienceIoTableImport"},
            {"op": "add_node", "node_id": "filt", "component_type": "SciencePreprocessFilter"},
            {"op": "connect", "source": "raw", "output": "table", "target": "filt", "input": "input_table"},
        ],
        catalog,
        permissions=perms,
        project_id="proj-1",
        ledger=ledger,
        run_id="run-gate",
        rationale="Add import and filter nodes",
    )
    assert ok_res.accepted is True
    assert ok_res.graph_version == 2
    assert ok_res.gate_details == {"structural": "passed", "policy": "passed", "compile": "passed"}

    # 2. Cyclic edge is rejected by structural gate; original flow W^(k) stays intact.
    cyclic_res = apply_checked_graph_update(
        ok_res.flow,
        [
            {"op": "add_node", "node_id": "filt2", "component_type": "SciencePreprocessFilter"},
            {"op": "connect", "source": "filt", "output": "table", "target": "filt2", "input": "input_table"},
            {"op": "connect", "source": "filt2", "output": "table", "target": "filt", "input": "input_table"},
        ],
        catalog,
        permissions=perms,
        project_id="proj-1",
        ledger=ledger,
        run_id="run-gate",
    )
    assert cyclic_res.accepted is False
    assert cyclic_res.digest == ok_res.digest
    assert any(r["code"] == "DAG_CYCLE_DETECTED" for r in cyclic_res.rejections)
    assert len(ledger.summarize_run("run-gate")["rejected_updates"]) == 1

    # 3. Adding external-data StudyUIAIAnalysis node without approval is rejected by policy gate.
    ai_res = apply_checked_graph_update(
        ok_res.flow,
        [{"op": "add_node", "node_id": "ai", "component_type": "StudyUIAIAnalysis"}],
        catalog,
        permissions=perms,
        project_id="proj-1",
        ledger=ledger,
        run_id="run-gate",
    )
    assert ai_res.accepted is False
    assert any(r["code"] == "EXTERNAL_AI_APPROVAL_REQUIRED" for r in ai_res.rejections)

    # 4. Adding a SECOND StudyUIAIAnalysis node to a flow that already has one still requires approval.
    approved_ai = apply_checked_graph_update(
        ok_res.flow,
        [{"op": "add_node", "node_id": "ai1", "component_type": "StudyUIAIAnalysis"}],
        catalog,
        permissions=perms,
        project_id="proj-1",
        allow_external_ai_without_approval=True,
        ledger=ledger,
        run_id="run-gate",
    )
    assert approved_ai.accepted is True
    second_ai = apply_checked_graph_update(
        approved_ai.flow,
        [{"op": "add_node", "node_id": "ai2", "component_type": "StudyUIAIAnalysis"}],
        catalog,
        permissions=perms,
        project_id="proj-1",
        ledger=ledger,
        run_id="run-gate",
    )
    assert second_ai.accepted is False
    assert any(r["code"] == "EXTERNAL_AI_APPROVAL_REQUIRED" for r in second_ai.rejections)
