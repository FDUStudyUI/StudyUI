"""Source code is embedded in each exported flow, including its imports."""

import base64
import hashlib
import json
import tempfile
from pathlib import Path
from typing import ClassVar

from lfx.custom import Component
from lfx.io import MultilineInput, Output
from lfx.schema import Data, DataFrame


class ScienceFixtureBundle(Component):
    display_name = "表格导入"
    description = "从文件或内嵌数据读取表格；源文件保持不变。"
    name = "ScienceFixtureBundle"
    icon = "FileSpreadsheet"
    inputs: ClassVar[list] = [
        MultilineInput(
            name="bundle_base64",
            display_name="内嵌数据（Base64 JSON）",
            value="e30=",
            advanced=True,
            show=False,
        )
    ]
    outputs: ClassVar[list] = [
        Output(name="table", display_name="样例表格", method="build_table", group_outputs=True),
        Output(name="data", display_name="文件与证据", method="build_data", group_outputs=True),
    ]

    def build_table(self) -> DataFrame:
        return DataFrame(json.loads(base64.b64decode(self.bundle_base64, validate=True)).get("records", []))

    def build_data(self) -> Data:
        bundle = json.loads(base64.b64decode(self.bundle_base64, validate=True))
        root = Path(tempfile.mkdtemp(prefix="studyui-science-"))
        outputs = root / "results"
        outputs.mkdir()
        paths = {"output": str(outputs)}
        for name, blob in bundle.get("assets", {}).items():
            if Path(name).name != name or name in {"", ".", "..", "output", "results"}:
                raise ValueError("Asset names must be simple unique filenames")
            raw = base64.b64decode(blob["base64"], validate=True)
            if hashlib.sha256(raw).hexdigest() != blob["sha256"]:
                raise ValueError(f"Embedded asset checksum mismatch: {name}")
            path = root / name
            path.write_bytes(raw)
            paths[name] = str(path)
        return Data(
            data={
                **bundle.get("data", {}),
                "asset_paths": paths,
                "synthetic": bool(bundle.get("synthetic", True)),
            }
        )
