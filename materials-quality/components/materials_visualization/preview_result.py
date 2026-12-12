"""Render the workflow's final outputs as one result card.

The preview node is the terminal of a manually run workflow: connect the leaf
node's table, report, artifacts and summary outputs to it and the canvas shows
what the run produced without involving the model.
"""

from __future__ import annotations

from lfx.custom import Component
from lfx.io import DataFrameInput, DataInput, MessageInput, Output
from lfx.schema import Data, DataFrame


class StudyUIResultPreview(Component):
    display_name = "结果预览"
    description = ""
    name = "StudyUIResultPreview"
    icon = "Eye"

    inputs = [
        DataFrameInput(name="input_table", display_name="结果表格", required=False),
        DataInput(name="input_data", display_name="报告与证据", required=False),
        DataInput(name="input_artifacts", display_name="生成文件", required=False, is_list=True),
        MessageInput(name="input_summary", display_name="运行摘要", required=False),
    ]
    outputs = [
        Output(name="result", display_name="结果", method="build_result", group_outputs=False),
    ]

    def build_result(self) -> Data:
        table = self.input_table
        rows = []
        columns = []
        if isinstance(table, DataFrame) and not table.empty:
            columns = [str(column) for column in table.columns]
            rows = table.head(10).to_dict(orient="records")
        artifacts = self.input_artifacts if isinstance(self.input_artifacts, list) else []
        artifact_rows = [
            {
                "name": item.get("name") or item.get("path") or "",
                "path": item.get("path") or "",
                "media_type": item.get("media_type") or "",
            }
            for item in artifacts
            if isinstance(item, dict)
        ]
        summary = str(self.input_summary) if self.input_summary is not None else ""
        record = {
            "rows": rows,
            "columns": columns,
            "row_count": int(len(table)) if isinstance(table, DataFrame) else 0,
            "artifacts": artifact_rows,
            "summary": summary,
            "data": self.input_data.data if isinstance(self.input_data, Data) else None,
        }
        return Data(data=record)
