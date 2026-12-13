import hashlib
import io
import json
import zipfile

import pytest
from lfx.schema import DataFrame

from materials_quality.agent.skill_registry import SkillRegistry
from materials_quality.agent.workflow import apply_actions, sanitize_installed_components


def _skill_zip(description="safe study skill", script="print('ok')"):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(
            "SKILL.md",
            f"---\nname: demo-skill\ndescription: {description}\nmetadata:\n  version: 1.0.0\n---\nUse the "
            f"supplied research context.\n",
        )
        archive.writestr("analyze.py", script)
    return output.getvalue()


def test_batch_node_configuration_is_bounded_validated_and_copy_only():
    from materials_quality.agent.workflow import MAX_BATCH_CONFIG_NODES

    flow = {
        "data": {
            "nodes": [
                {"id": node_id, "data": {"node": {"template": {"cfg_value": {"value": None}}}}}
                for node_id in ("first", "second")
            ],
            "edges": [],
        }
    }
    candidate, descriptions = apply_actions(
        flow,
        [
            {
                "op": "set_nodes_config",
                "configs": {"first": {"cfg_value": 1}, "second": {"cfg_value": ["HV", "HBW"]}},
            }
        ],
        {},
    )
    assert [node["data"]["node"]["template"]["cfg_value"]["value"] for node in flow["data"]["nodes"]] == [
        None,
        None,
    ]
    assert [
        node["data"]["node"]["template"]["cfg_value"]["value"] for node in candidate["data"]["nodes"]
    ] == [
        1,
        ["HV", "HBW"],
    ]
    assert descriptions == ["批量配置 2 个节点"]

    with pytest.raises(ValueError, match="Unknown node input"):
        apply_actions(
            flow,
            [
                {
                    "op": "set_nodes_config",
                    "configs": {"first": {"cfg_value": 2}, "second": {"not_a_field": 3}},
                }
            ],
            {},
        )
    assert [node["data"]["node"]["template"]["cfg_value"]["value"] for node in flow["data"]["nodes"]] == [
        None,
        None,
    ]

    too_many = {
        "data": {
            "nodes": [
                {"id": str(index), "data": {"node": {"template": {"cfg_value": {"value": None}}}}}
                for index in range(MAX_BATCH_CONFIG_NODES + 1)
            ],
            "edges": [],
        }
    }
    with pytest.raises(ValueError, match="requires 1 to"):
        apply_actions(
            too_many,
            [
                {
                    "op": "set_nodes_config",
                    "configs": {
                        str(index): {"cfg_value": index} for index in range(MAX_BATCH_CONFIG_NODES + 1)
                    },
                }
            ],
            {},
        )


def test_skill_import_hash_update_history_and_review_reset(tmp_path):
    registry = SkillRegistry(tmp_path / "skills")
    first = registry.import_zip("demo.zip", _skill_zip())
    expected = hashlib.sha256(b"print('ok')").hexdigest()
    assert first["resources"]["analyze.py"] == expected
    assert "upload.zip" not in first["resources"]
    registry.trust(first["name"], first["sha256"])
    second = registry.update_zip(
        "demo.zip", _skill_zip(script="print('updated')"), first["name"], first["sha256"]
    )
    assert second["sha256"] != first["sha256"]
    assert not second["trusted"] and not second["enabled"]
    assert first["sha256"] in second["version_history"]
    assert (tmp_path / "skills" / ".versions" / first["name"] / first["sha256"] / "SKILL.md").is_file()
    with pytest.raises(ValueError, match="变化"):
        registry.update_zip("demo.zip", _skill_zip(), first["name"], first["sha256"])


def test_agent_graph_connections_have_canvas_handles_and_auto_layout():
    catalog = {
        "materials_sources": {
            "RawSource": {
                "display_name": "Raw source",
                "template": {},
                "outputs": [{"name": "table", "types": ["DataFrame"]}],
            }
        },
        "materials_skills": {
            "StudyUIAIAnalysis": {
                "display_name": "AI 分析",
                "template": {
                    "input_table": {"type": "DataFrame", "input_types": ["DataFrame"]},
                    "analysis_request": {"type": "str"},
                },
                "outputs": [],
            }
        },
    }
    flow = {"id": "test", "data": {"nodes": [], "edges": []}}
    actions = [
        {"op": "add_node", "component_type": "RawSource", "node_id": "raw"},
        {"op": "add_node", "component_type": "StudyUIAIAnalysis", "node_id": "analysis"},
        {"op": "connect", "source": "raw", "output": "table", "target": "analysis", "input": "input_table"},
    ]
    result, _ = apply_actions(flow, actions, catalog)
    assert result["data"]["nodes"][0]["position"] != result["data"]["nodes"][1]["position"]
    edge = result["data"]["edges"][0]
    assert edge["source"] == "raw" and edge["target"] == "analysis"
    assert set(edge) == {"source", "target", "data"}
    assert edge["data"]["sourceHandle"]["name"] == "table"
    assert edge["data"]["sourceHandle"]["dataType"] == "RawSource"
    assert edge["data"]["targetHandle"]["fieldName"] == "input_table"
    assert edge["data"]["targetHandle"]["type"] == "DataFrame"
    assert edge["data"]["sourceHandle"]["name"] == "table"


def test_workflow_rebinding_restores_active_science_form_fields():
    from materials_quality.science.catalog import component_class

    component = component_class("preprocess.reshape")()
    installed = component.to_frontend_node()["data"]["node"]
    saved = component.to_frontend_node()
    saved["id"] = "reshape"
    saved["data"]["id"] = "reshape"
    saved["data"]["type"] = "SciencePreprocessReshape"
    template = saved["data"]["node"]["template"]
    # Emulate a saved graph whose template was created with method=types and
    # later switched to wide_to_long without refreshing conditional visibility.
    template["cfg_method"]["value"] = "wide_to_long"
    template["cfg_id_vars"]["value"] = ["sample_id"]
    template["cfg_value_vars"]["value"] = ["0", "30"]
    assert template["cfg_id_vars"]["show"] is False

    flow = {"id": "legacy", "data": {"nodes": [saved], "edges": []}}
    catalog = {"materials_preprocessing": {"SciencePreprocessReshape": installed}}
    rebound = sanitize_installed_components(flow, catalog)
    restored = rebound["data"]["nodes"][0]["data"]["node"]["template"]
    assert restored["cfg_id_vars"]["value"] == ["sample_id"]
    assert restored["cfg_value_vars"]["value"] == ["0", "30"]
    assert restored["cfg_id_vars"]["show"] is True
    assert restored["cfg_value_vars"]["show"] is True


def test_ai_analysis_subagent_requires_approval_and_reports_chunk_coverage(monkeypatch, tmp_path):
    from components.materials_skills.ai_analysis import StudyUIAIAnalysis
    from materials_quality.agent.execution_context import external_data_approval, reset_external_data_approval

    class FakeModel:
        def __init__(self):
            self.calls = []

        def complete(self, messages, tools, *, max_tokens=3000):
            payload = json.loads(messages[-1]["content"])
            self.calls.append(payload)
            empty = {
                "conclusions": ["描述性观察"],
                "evidence": [{"claim": "原始记录", "row_references": [1]}],
                "limitations": [],
                "unresolved": [],
            }
            return {"content": json.dumps(empty, ensure_ascii=False)}

    fake = FakeModel()
    monkeypatch.setattr(StudyUIAIAnalysis, "_model", lambda self: fake)
    node = StudyUIAIAnalysis().set(
        input_table=DataFrame({"value": list(range(160))}), analysis_request="总结数据分布，不推断因果。"
    )
    with pytest.raises(PermissionError, match="StudyUI"):
        node.build_analysis()
    token = external_data_approval(True)
    try:
        result = node.build_analysis().data
        summary = node.build_summary().text
    finally:
        reset_external_data_approval(token)
    assert result["coverage"]["total_rows"] == 160
    assert result["coverage"]["analyzed_rows"] == 160
    assert result["coverage"]["chunk_count"] == 2
    assert len(result["coverage"]["input_sha256"]) == 64
    assert len(fake.calls) == 3
    assert "160/160" in summary


def test_model_profiles_keep_credentials_out_of_json_and_public_api(tmp_path, monkeypatch):
    from materials_quality.agent.model_profiles import ModelProfiles

    class FakeKeyring:
        values = {}

        @classmethod
        def set_password(cls, service, ref, value):
            cls.values[(service, ref)] = value

        @classmethod
        def get_password(cls, service, ref):
            return cls.values.get((service, ref))

        @classmethod
        def delete_password(cls, service, ref):
            cls.values.pop((service, ref), None)

    monkeypatch.setattr(ModelProfiles, "_keyring", staticmethod(lambda: FakeKeyring))
    path = tmp_path / "settings.json"
    profiles = ModelProfiles(path)
    first = profiles.save(
        name="DeepSeek",
        base_url="https://api.deepseek.com",
        model="deepseek-flash",
        api_key="test-secret",
        reasoning_effort="max",
        max_output_tokens=65536,
    )
    profiles.save(name="Local", base_url="http://127.0.0.1:1234/v1", model="local-model", create_new=True)
    assert len(profiles.list_profiles()) == 2
    profiles.activate(first["id"])
    public = json.dumps(profiles.public())
    assert "test-secret" not in public
    assert "test-secret" not in path.read_text(encoding="utf-8")
    assert profiles.public()["model"] == "deepseek-flash"
    assert profiles.public()["reasoning_effort"] == "max"
    assert profiles.public()["max_output_tokens"] == 65536
    profiles.save(name="DeepSeek", base_url="https://api.deepseek.com", model="deepseek-flash")
    assert profiles.public()["reasoning_effort"] == "max"
    assert profiles.public()["max_output_tokens"] == 65536
    with pytest.raises(ValueError, match="思考等级"):
        profiles.save(
            name="DeepSeek",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            reasoning_effort="extreme",
        )
    with pytest.raises(ValueError, match="最大输出"):
        profiles.save(
            name="DeepSeek",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            max_output_tokens=100_000_001,
        )
    profiles.remove(profiles.list_profiles()[1]["id"])
    assert len(profiles.list_profiles()) == 1


def test_lfx_debug_outputs_summarize_tables_and_collect_only_declared_artifacts(tmp_path):
    from materials_quality.agent.result_payloads import _artifact_candidates, _compact_run_result

    source = tmp_path / "verified.csv"
    source.write_text("x,y\n1,2\n", encoding="utf-8")
    payload = {
        "outputs": [
            {
                "inputs": {},
                "outputs": [
                    {
                        "component_id": "export",
                        "results": {
                            "table": [
                                {"path": "not-a-declared-artifact", "x": 1, "y": "measurement-secret"},
                                {"x": 2, "y": 3},
                            ],
                            "report": {
                                "data": {
                                    "input_rows": 7660,
                                    "output_rows": 7624,
                                    "input_sha256": "a" * 64,
                                    "source_files": [{"path": r"C:\private\raw.xy", "sha256": "b" * 64}],
                                }
                            },
                            "artifacts": [{"path": str(source), "sha256": "c" * 64}],
                        },
                    }
                ],
            }
        ]
    }

    assert _artifact_candidates(payload) == [str(source)]
    summary = _compact_run_result(payload)
    rendered = json.dumps(summary, ensure_ascii=False)
    assert '"rows": 2' in rendered
    assert '"input_rows": 7660' in rendered
    assert '"output_rows": 7624' in rendered
    assert "measurement-secret" not in rendered
    assert r"C:\private" not in rendered


def test_lfx_serialized_data_wrappers_preserve_aggregate_metadata_and_real_artifacts(tmp_path):
    from materials_quality.agent.result_payloads import _artifact_candidates, _compact_run_result

    artifact = tmp_path / "processed.csv"
    artifact.write_text("x,y\n1,2\n", encoding="utf-8")
    payload = {
        "outputs": [
            {
                "outputs": [
                    {
                        "component_id": "raw-import",
                        "results": {
                            "table": {
                                "text_key": "text",
                                "data": [
                                    {"two_theta_deg": 20.0, "intensity_counts": "must-not-leak"},
                                    {"two_theta_deg": 20.1, "intensity_counts": "must-not-leak"},
                                ],
                            },
                            "features": [{"peak_position": 31.2, "height": 12.0, "fwhm": 0.4}],
                            "report": {
                                "text_key": "text",
                                "data": {
                                    "schema_version": "science-result/1",
                                    "execution_status": "completed",
                                    "data": {
                                        "input_rows": 7660,
                                        "output_rows": 7624,
                                        "input_sha256": "a" * 64,
                                        "source_files": [{"path": r"C:\private\raw.xy", "sha256": "b" * 64}],
                                    },
                                    "table_summary": {"rows": 7624, "columns": ["two_theta_deg"]},
                                },
                            },
                            "summary": {"text_key": "text", "data": {"text": "7624 行，1 列"}},
                        },
                        "outputs": {
                            "table": {"type": "array", "message": [{"message": "display-only"}]},
                            "report": {"type": "message", "message": "display-only"},
                        },
                    },
                    {
                        "component_id": "export",
                        "results": {
                            "artifacts": [
                                {"path": str(artifact), "sha256": "c" * 64},
                                {"path": "array", "sha256": "d" * 64},
                            ]
                        },
                    },
                ]
            }
        ]
    }

    assert _artifact_candidates(payload) == [str(artifact)]
    summary = _compact_run_result(payload)
    raw_node, export_node = summary["outputs"]
    rendered = json.dumps(summary, ensure_ascii=False)
    assert raw_node["outputs"]["table"] == {"rows": 2, "columns": ["two_theta_deg", "intensity_counts"]}
    assert raw_node["outputs"]["features"] == {"rows": 1, "columns": ["peak_position", "height", "fwhm"]}
    assert raw_node["outputs"]["report"]["data"]["input_sha256"] == "a" * 64
    assert raw_node["outputs"]["summary"] == {
        "text": "7624 行，1 列",
        "text_is_excerpt": False,
        "text_characters": len("7624 行，1 列"),
    }
    assert export_node["outputs"]["artifacts"] == {"count": 1, "files": ["processed.csv"]}
    assert "must-not-leak" not in rendered
    assert "display-only" not in rendered
    assert r"C:\private" not in rendered


def test_ai_analysis_sends_connected_image_to_vision_model_and_audits_coverage(monkeypatch, tmp_path):
    from lfx.schema import Data
    from PIL import Image

    from components.materials_skills.ai_analysis import StudyUIAIAnalysis
    from materials_quality.agent.execution_context import (
        begin_upstream_image_scope,
        external_data_approval,
        reset_external_data_approval,
        reset_upstream_image_scope,
    )
    from materials_quality.science.io_nodes import image_import

    image_path = tmp_path / "specimen.png"
    Image.new("RGB", (24, 18), color=(20, 80, 130)).save(image_path)

    class FakeVisionModel:
        supports_vision = True

        def __init__(self):
            self.image_requests = 0

        def complete(self, messages, _tools, *, max_tokens=3000):
            content = messages[-1]["content"]
            if isinstance(content, list):
                self.image_requests += 1
                assert any(item.get("type") == "image_url" for item in content)
                prompt = json.loads(next(item["text"] for item in content if item.get("type") == "text"))
                assert prompt["image_reference"]["image_id"] == "image_1"
                assert str(image_path) not in json.dumps(prompt)
            result = {
                "conclusions": ["图像中可见试样轮廓。"],
                "evidence": [{"claim": "可见细长试样", "source_refs": ["image_1"]}],
                "features": [{"feature": "轮廓连续性", "selected": True, "rationale": "边界可见"}],
                "limitations": ["图像未提供标尺，不能估算实际尺寸。"],
                "unresolved": [],
                "report_markdown": "# 图像观察\n\n未依据像素估算物理尺寸。",
            }
            return {"content": json.dumps(result, ensure_ascii=False)}

    model = FakeVisionModel()
    monkeypatch.setattr(StudyUIAIAnalysis, "_model", lambda _node: model)
    image_scope = begin_upstream_image_scope()
    approval = None
    try:
        upstream_image = image_import(config={"path": str(image_path)})
        node = StudyUIAIAnalysis().set(
            input_data=Data(data=upstream_image.data),
            analysis_request="检查试样图像中的可见特征，不推断物理尺寸。",
        )
        approval = external_data_approval(True)
        result = node.build_analysis().data
    finally:
        if approval is not None:
            reset_external_data_approval(approval)
        reset_upstream_image_scope(image_scope)

    assert model.image_requests == 1
    assert result["coverage"]["images_analyzed"] == 1
    assert result["coverage"]["image_references"][0]["width"] == 24
    assert "不能估算实际尺寸" in result["limitations"][0]


def test_ai_analysis_rejects_image_path_not_registered_by_upstream_import(tmp_path):
    from lfx.schema import Data
    from PIL import Image

    from components.materials_skills.ai_analysis import StudyUIAIAnalysis
    from materials_quality.agent.execution_context import (
        begin_upstream_image_scope,
        reset_upstream_image_scope,
    )

    image_path = tmp_path / "unconnected.png"
    Image.new("RGB", (4, 4)).save(image_path)
    token = begin_upstream_image_scope()
    try:
        node = StudyUIAIAnalysis().set(
            input_data=Data(data={"file_path": str(image_path)}),
            analysis_request="描述图像。",
        )
        with pytest.raises(ValueError, match="已登记图像导入节点"):
            node._load_images(node._input_payload(node.input_data))
    finally:
        reset_upstream_image_scope(token)


def test_ai_analysis_report_uses_computed_hashes_and_lists_candidate_features():
    from components.materials_skills.ai_analysis import StudyUIAIAnalysis

    fake_hash = "d" * 64
    source_hash = "2" * 64
    input_fingerprint = "3" * 64
    report = StudyUIAIAnalysis._report_text(
        "Describe the image",
        {
            "report_markdown": f"# Observation\n\nModel claim SHA-256: {fake_hash}\nVisible: a specimen.",
            "features": [
                {
                    "feature": "edge continuity",
                    "selected": True,
                    "rationale": "both visible edges remain continuous",
                    "evidence": ["image_1"],
                }
            ],
            "coverage": {
                "total_rows": 0,
                "analyzed_rows": 0,
                "omitted_rows": 0,
                "chunk_count": 0,
                "images_total": 1,
                "images_analyzed": 1,
                "input_sha256": input_fingerprint,
                "image_references": [
                    {
                        "image_id": "image_1",
                        "source_sha256": source_hash,
                        "width": 24,
                        "height": 18,
                    }
                ],
            },
        },
    )

    assert fake_hash not in report
    assert input_fingerprint in report
    assert source_hash in report
    assert "edge continuity" in report
    assert "AI 输入指纹" in report


def test_ai_subagent_feature_rows_are_returned_to_main_agent():
    from materials_quality.agent.result_payloads import _compact_run_result

    payload = {
        "outputs": [
            {
                "outputs": [
                    {
                        "component_id": "ai",
                        "results": {
                            "features": {
                                "data": [
                                    {
                                        "feature": "peak width",
                                        "selected": True,
                                        "rationale": "separates sample groups",
                                        "evidence": "image_1",
                                        "confidence": 0.8,
                                    }
                                ]
                            }
                        },
                    }
                ]
            }
        ]
    }
    flow = {"data": {"nodes": [{"id": "ai", "data": {"type": "StudyUIAIAnalysis"}}]}}

    result = _compact_run_result(payload, flow=flow)
    features = result["outputs"][0]["outputs"]["features"]["generated_features"]
    assert features[0]["feature"] == "peak width"
    assert features[0]["selected"] is True
    assert features[0]["rationale"] == "separates sample groups"


def test_ai_feature_preview_reports_total_and_omitted_rows():
    from materials_quality.agent.result_payloads import _compact_run_result

    records = [{"feature": f"feature_{index}", "selected": index % 2 == 0} for index in range(13)]
    payload = {"outputs": [{"outputs": [{"component_id": "ai", "results": {"features": records}}]}]}
    flow = {"data": {"nodes": [{"id": "ai", "data": {"type": "StudyUIAIAnalysis"}}]}}

    features = _compact_run_result(payload, flow=flow)["outputs"][0]["outputs"]["features"]
    assert features["generated_features_total"] == 13
    assert features["generated_features_previewed"] == 12
    assert features["generated_features_omitted"] == 1


def test_message_summary_finds_nested_lfx_text_after_empty_wrapper():
    from materials_quality.agent.result_payloads import _message_or_report_summary

    result = _message_or_report_summary(
        {"text": "", "message": {"data": {"text": "Image import completed."}}}
    )
    assert result["text"] == "Image import completed."
    assert result["text_is_excerpt"] is False


def test_bounded_run_keeps_image_metadata_and_feature_preview_counts():
    from materials_quality.agent.result_payloads import _bounded_tool_content

    outputs = [
        {
            "node_id": "image_import",
            "outputs": {
                "report": {"format": "PNG", "width": 640, "height": 480, "mode": "RGBA", "frames": 1},
                "summary": {"text": "", "text_characters": 0, "text_is_excerpt": False},
            },
        },
        {
            "node_id": "ai",
            "outputs": {
                "features": {
                    "rows": 13,
                    "columns": ["feature", "selected"],
                    "generated_features": [{"feature": str(i), "selected": i % 2 == 0} for i in range(12)],
                    "generated_features_total": 13,
                    "generated_features_previewed": 12,
                    "generated_features_omitted": 1,
                }
            },
        },
    ]
    result = {
        "status": "completed",
        "result": {
            "outputs": outputs
            + [{"node_id": str(i), "outputs": {"analysis": {"text": "x" * 2000}}} for i in range(4)]
        },
        "artifacts": [],
    }

    bounded = json.loads(_bounded_tool_content("run_workflow", result))
    image_node = next(item for item in bounded["result"]["outputs"] if item["node_id"] == "image_import")
    ai_node = next(item for item in bounded["result"]["outputs"] if item["node_id"] == "ai")
    image = image_node["outputs"]["report"]
    features = ai_node["outputs"]["features"]
    assert image["format"] == "PNG" and image["width"] == 640 and image["height"] == 480
    assert features["generated_features_total"] == 13
    assert features["generated_features_previewed"] == 12
    assert features["generated_features_omitted"] == 1


def test_hdf5_browse_summary_exposes_structure_but_drops_attribute_values():
    from materials_quality.agent.result_payloads import _bounded_run_workflow_result, _compact_run_result

    rows = [
        {
            "path": f"ParticleScannerScan_0/Particle_{index}/alinger.z_scan_0",
            "kind": "dataset",
            "shape": "20,1044",
            "dtype": "float64",
            "attrs": {"background": ["private-measurement-array"]},
            "readable": True,
            "blocked_reason": "",
            "chunks": "contiguous",
        }
        for index in range(1_360)
    ]
    payload = {
        "outputs": [
            {
                "outputs": [
                    {
                        "component_id": "h5_browse",
                        "results": {"table": {"text_key": "text", "data": rows}},
                    }
                ]
            }
        ]
    }
    flow = {"data": {"nodes": [{"id": "h5_browse", "data": {"type": "ScienceIoInstrumentImport"}}]}}
    compact = _compact_run_result(payload, flow=flow)
    structure = compact["outputs"][0]["outputs"]["table"]["instrument_structure"]
    bounded = _bounded_run_workflow_result(
        {
            "status": "completed",
            "flow_name": "HDF5 browse",
            "result": compact,
            "artifacts": [],
        }
    )
    encoded = json.dumps(bounded, ensure_ascii=False)

    assert structure["metadata_rows"] == 1_360
    assert structure["readable_datasets"] == 1_360
    assert structure["path_patterns"][0]["shape"] == "20×1044"
    assert len(structure["path_patterns"][0]["example_paths"]) == 2
    assert structure["attributes_values_included"] is False
    assert "private-measurement-array" not in encoded


def test_ai_subagent_structured_provenance_reaches_main_agent():
    from materials_quality.agent.result_payloads import _compact_run_result

    payload = {
        "outputs": [
            {
                "outputs": [
                    {
                        "component_id": "ai",
                        "results": {
                            "analysis": {
                                "data": {
                                    "coverage": {
                                        "total_rows": 0,
                                        "analyzed_rows": 0,
                                        "images_total": 1,
                                        "images_analyzed": 1,
                                        "input_sha256": "a" * 64,
                                        "image_references": [
                                            {
                                                "image_id": "image_1",
                                                "source_sha256": "b" * 64,
                                                "width": 24,
                                                "height": 18,
                                            }
                                        ],
                                    },
                                    "limitations": ["No scale calibration was provided."],
                                    "private_unapproved_field": "must be omitted",
                                }
                            }
                        },
                    }
                ]
            }
        ]
    }
    flow = {"data": {"nodes": [{"id": "ai", "data": {"type": "StudyUIAIAnalysis"}}]}}

    analysis = _compact_run_result(payload, flow=flow)["outputs"][0]["outputs"]["analysis"]
    assert analysis["coverage"]["input_sha256"] == "a" * 64
    assert analysis["coverage"]["image_references"][0]["source_sha256"] == "b" * 64
    assert analysis["limitations"] == ["No scale calibration was provided."]
    assert "private_unapproved_field" not in json.dumps(analysis)


def test_mechanics_skill_requires_mechanical_data_not_specimen_imagery(tmp_path):
    registry = SkillRegistry(tmp_path / "skills")

    image_selection = registry.select_for_task("观察拉伸试样图像的几何轮廓与表面标记")
    data_selection = registry.select_for_task("分析公开拉伸数据的工程应力应变曲线并计算弹性模量")

    assert "studyui-mechanics-analysis" not in {item["name"] for item in image_selection["selected"]}
    assert "studyui-mechanics-analysis" in {item["name"] for item in data_selection["selected"]}


def test_ai_analysis_inherits_the_active_studyui_model():
    from components.materials_skills.ai_analysis import StudyUIAIAnalysis
    from materials_quality.agent.execution_context import (
        reset_subagent_model_scope,
        subagent_model_scope,
    )

    configured_model = object()
    token = subagent_model_scope(configured_model)
    try:
        assert StudyUIAIAnalysis()._model() is configured_model
    finally:
        reset_subagent_model_scope(token)


def test_component_search_ranks_exact_fields_and_keeps_tool_json_valid(tmp_path):
    import json

    from materials_quality.agent.result_payloads import _bounded_tool_content
    from materials_quality.agent.workflow import component_catalog_summary

    catalog = {
        "materials_sources": {
            "ScienceIoDatabaseImport": {
                "display_name": "Database import",
                "description": "Read a database table",
                "template": {"cfg_path": {"type": "str", "display_name": "Path"}},
                "outputs": [{"name": "table", "types": ["Table"]}],
            },
            "ScienceIoTableImport": {
                "display_name": "Raw table import",
                "description": "Import raw delimited experimental files",
                "template": {
                    **{
                        f"cfg_field_{index}": {
                            "type": "str",
                            "display_name": f"Field {index}",
                            "value": "x" * 200,
                        }
                        for index in range(20)
                    },
                    "cfg_delimiter": {"type": "str", "display_name": "Delimiter"},
                    "code": {"type": "code", "display_name": "Code", "value": "secret-code"},
                },
                "outputs": [{"name": "table", "types": ["Table"]}],
            },
        }
    }
    rows = component_catalog_summary(catalog, "CSV import delimiter", limit=5)
    assert rows[0]["type"] == "ScienceIoTableImport"
    assert all(row["name"] != "code" for row in rows[0]["inputs"])

    content = _bounded_tool_content("list_components", {"components": rows})
    assert len(content) <= 8_000
    assert json.loads(content)["components"][0]["type"] == "ScienceIoTableImport"

    plots = component_catalog_summary(
        {
            "materials_visualization": {
                "ScienceVizSpectra": {
                    "display_name": "Curve plot",
                    "description": "Plot selected x-y series",
                    "template": {
                        "cfg_x": {"type": "str", "display_name": "X"},
                        "cfg_columns": {"type": "str", "list": True, "display_name": "Y series"},
                        "cfg_conditions": {
                            "type": "table",
                            "display_name": "Conditions",
                            "table_schema": [
                                {"name": "column", "type": "str"},
                                {"name": "op", "type": "str"},
                            ],
                        },
                    },
                    "outputs": [{"name": "artifacts", "types": ["File"]}],
                },
                "ScienceExportReport": {
                    "display_name": "Report export",
                    "description": "Export a report",
                    "template": {"cfg_format": {"type": "str", "display_name": "Format"}},
                    "outputs": [],
                },
            }
        },
        "line chart plot",
        limit=5,
    )
    assert plots[0]["type"] == "ScienceVizSpectra"
    assert next(field for field in plots[0]["inputs"] if field["name"] == "cfg_columns")["is_list"] is True
    assert (
        next(field for field in plots[0]["inputs"] if field["name"] == "cfg_conditions")["table_schema"][1][
            "name"
        ]
        == "op"
    )


def test_oversized_tool_result_is_valid_json():
    import json

    from materials_quality.agent.result_payloads import _bounded_tool_content

    content = _bounded_tool_content("search_literature", {"detail": "x" * 20_000})
    parsed = json.loads(content)
    assert parsed["truncated"] is True
    assert parsed["tool"] == "search_literature"


def test_missing_report_preserves_per_column_counts_without_rows():
    from materials_quality.agent.result_payloads import _message_or_report_summary

    report = {
        "data": {
            "metrics": {
                "columns": {"voltage": {"missing_count": 3, "missing_ratio": 0.3}},
                "rows": [{"row_position": 1, "value": "private"}],
            },
            "provenance": {"mode": "shared", "source": {"source_name": "raw.csv", "source_sha256": "abc"}},
        }
    }
    result = _message_or_report_summary(report)
    assert result["metrics"]["columns"]["voltage"] == {"missing_count": 3, "missing_ratio": 0.3}
    assert "rows" not in result["metrics"]
    assert result["provenance"]["source"]["source_name"] == "raw.csv"
    assert "private" not in str(result)


def test_large_workflow_inspection_preserves_graph_instead_of_generic_truncation():
    import json

    from materials_quality.agent.result_payloads import _bounded_tool_content

    summary = {
        "id": "flow",
        "name": "large",
        "node_count": 8,
        "edge_count": 1,
        "nodes": [
            {
                "id": f"node-{i}",
                "component": "ScienceIoTableImport",
                "config": {"long_setting": "x" * 2000},
                "inputs": [],
                "outputs": [{"name": "table"}],
            }
            for i in range(8)
        ],
        "edges": [
            {
                "source": "node-0",
                "target": "node-1",
                "sourceHandle": {"id": "node-0", "name": "table"},
                "targetHandle": {"id": "node-1", "fieldName": "input_table"},
            }
        ],
    }
    result = json.loads(_bounded_tool_content("inspect_workflow", summary))
    assert len(result["nodes"]) == 8
    assert result["edges"][0]["output"] == "table"
    assert result["edges"][0]["input"] == "input_table"
    assert "result_keys" not in result


def test_known_aggregate_outputs_are_visible_while_raw_measurements_remain_hidden():
    import json

    from materials_quality.agent.result_payloads import _compact_run_result

    payload = {
        "outputs": [
            {
                "outputs": [
                    {"component_id": "raw", "results": {"table": [{"signal": "raw-secret", "x": 1.234}]}},
                    {
                        "component_id": "stats",
                        "results": {
                            "table": {
                                "data": [
                                    {"group": "A", "signal_mean": 2.5, "signal_count": 10},
                                    {"group": "B", "signal_mean": 3.5, "signal_count": 12},
                                ]
                            }
                        },
                    },
                ]
            }
        ]
    }
    flow = {
        "data": {
            "nodes": [
                {"id": "raw", "data": {"type": "ScienceIoTableImport"}},
                {"id": "stats", "data": {"type": "ScienceStatsGrouped"}},
            ]
        }
    }
    result = _compact_run_result(payload, flow=flow)
    rendered = json.dumps(result)
    assert "raw-secret" not in rendered and "1.234" not in rendered
    derived = result["outputs"][1]["outputs"]["table"]
    assert derived["aggregate_preview"][0]["signal_mean"] == 2.5
    assert derived["aggregate_ranges"]["signal_count"] == {"min": 10, "max": 12}


def test_oversized_workflow_run_keeps_compact_quantitative_summaries_and_artifacts():
    import json

    from materials_quality.agent.result_payloads import _bounded_tool_content

    outputs = []
    for index in range(32):
        ranges = {
            f"metric_{column}_mean": {"min": column + 0.25, "max": column + 1.75} for column in range(28)
        }
        outputs.append(
            {
                "node_id": f"stats-{index}",
                "outputs": {
                    "table": {
                        "rows": 400,
                        "columns": [f"column_{column}" for column in range(80)],
                        "aggregate_total_rows": 400,
                        "aggregate_suppressed_rows": 0,
                        "aggregate_preview": [
                            {"mean": 2.5, "raw_value": "private measurement"} for _ in range(8)
                        ],
                        "aggregate_ranges": ranges,
                        "scope": "derived aggregate output",
                    }
                },
            }
        )
    result = {
        "status": "completed",
        "flow_name": "experiment",
        "result": {"session_id": "session", "outputs": outputs},
        "artifacts": [
            {"id": f"artifact-{index}", "name": f"result-{index}.csv", "sha256": "a" * 64, "size": 100}
            for index in range(30)
        ],
    }

    content = _bounded_tool_content("run_workflow", result)
    parsed = json.loads(content)
    assert len(content) <= 8_000
    assert parsed["status"] == "completed"
    preserved = parsed["result"]["outputs"][0]["outputs"]["table"]
    assert preserved["aggregate_ranges"]["metric_0_mean"] == {"min": 0.25, "max": 1.75}
    assert parsed["artifacts"][0]["sha256"] == "a" * 64
    assert "private measurement" not in content
    assert "result_keys" not in parsed


def test_singleton_group_mean_is_not_exposed_as_aggregate():
    import json

    from materials_quality.agent.result_payloads import _compact_run_result

    payload = {
        "outputs": [
            {
                "outputs": [
                    {
                        "component_id": "stats",
                        "results": {
                            "table": [
                                {"group": "private-id", "value_count": 1, "value_mean": 713.42},
                                {"group": "B", "value_count": 2, "value_mean": 10.0},
                            ]
                        },
                    }
                ]
            }
        ]
    }
    flow = {"data": {"nodes": [{"id": "stats", "data": {"type": "ScienceStatsGrouped"}}]}}
    result = _compact_run_result(payload, flow=flow)
    assert "713.42" not in json.dumps(result)
    assert "private-id" not in json.dumps(result)
    assert result["outputs"][0]["outputs"]["table"]["aggregate_suppressed_rows"] == 1


def test_runtime_message_wrapped_aggregate_is_available_for_reporting():
    from materials_quality.agent.result_payloads import _compact_run_result

    payload = {
        "outputs": [
            {
                "outputs": [
                    {
                        "component_id": "stats",
                        "results": {},
                        "outputs": {
                            "table": {
                                "message": [{"time_point": "0s", "signal_count": 1600, "signal_mean": 0.25}],
                                "type": "dataframe",
                            }
                        },
                    }
                ]
            }
        ]
    }
    flow = {"data": {"nodes": [{"id": "stats", "data": {"type": "ScienceStatsGrouped"}}]}}
    table = _compact_run_result(payload, flow=flow)["outputs"][0]["outputs"]["table"]
    assert table["aggregate_preview"][0]["signal_mean"] == 0.25
    assert table["aggregate_ranges"]["signal_count"] == {"min": 1600, "max": 1600}


def test_long_node_report_is_marked_as_context_excerpt_not_source_truncation():
    from materials_quality.agent.result_payloads import _message_or_report_summary

    summary = _message_or_report_summary({"text": "report text " * 300})
    assert summary["text_is_excerpt"] is True
    assert summary["text_characters"] == len("report text " * 300)
    assert len(summary["text"]) == 2400


def test_workflow_summary_and_tool_reply_omit_component_source_code():
    import json

    from materials_quality.agent.result_payloads import _bounded_tool_content
    from materials_quality.agent.workflow import flow_summary

    flow = {
        "id": "flow-1",
        "name": "test",
        "data": {
            "nodes": [
                {
                    "id": "import",
                    "data": {
                        "type": "ScienceIoTableImport",
                        "node": {
                            "display_name": "Table import",
                            "template": {
                                "cfg_path": {"value": "D:\\data\\raw.csv"},
                                "input_data": {"value": "private table payload"},
                                "code": {"value": "x" * 20_000},
                                "config_json": {"value": '{"raw":"x"}'},
                            },
                            "outputs": [],
                        },
                    },
                }
            ],
            "edges": [],
        },
    }
    summary = flow_summary(flow)
    assert "code" not in summary["nodes"][0]["config"]
    assert "input_data" not in summary["nodes"][0]["config"]
    assert "config_json" not in summary["nodes"][0]["config"]
    assert "code" not in summary["nodes"][0]["inputs"]

    content = _bounded_tool_content("inspect_workflow", summary)
    assert len(content) < 8_000
    assert "private table payload" not in content
    assert "x" * 2_000 not in content
    assert json.loads(content)["node_count"] == 1
