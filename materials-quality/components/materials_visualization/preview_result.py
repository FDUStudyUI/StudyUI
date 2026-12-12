"""Show what a manually run workflow produced, without a model call.

The preview node is the terminal of a workflow: wire the leaf node's table,
report, artifacts and summary into it, and the run result panel renders a table
preview, the produced files and the run summary.
"""

from __future__ import annotations

from lfx.custom import Component
from lfx.io import DataFrameInput, DataInput, MessageInput, Output
from lfx.schema import Data, DataFrame

MAX_PREVIEW_ROWS = 20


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
        Output(name="table", display_name="预览表格", method="build_preview_table", group_outputs=False),
        Output(name="report", display_name="预览摘要", method="build_report", group_outputs=False),
    ]

    def _rows(self):
        table = self.input_table
        if isinstance(table, DataFrame) and not table.empty:
            return table.head(MAX_PREVIEW_ROWS), int(len(table))
        data = self.input_data
        if isinstance(data, Data) and isinstance(data.data, dict):
            records = data.data.get("rows")
            if isinstance(records, list) and records and isinstance(records[0], dict):
                return DataFrame(records[:MAX_PREVIEW_ROWS]), len(records)
        return DataFrame(), 0

    def build_preview_table(self) -> DataFrame:
        table, _count = self._rows()
        return table

    def _artifact_rows(self):
        items = self.input_artifacts if isinstance(self.input_artifacts, list) else []
        rows = []
        for item in items:
            if not isinstance(item, dict):
                continue
            path = item.get("path") or ""
            rows.append(
                {
                    "name": item.get("name") or path or "",
                    "path": path,
                    "media_type": item.get("media_type") or "",
                    "url": item.get("url") or path,
                }
            )
        return rows

    def build_report(self) -> Data:
        table, row_count = self._rows()
        data = self.input_data
        payload = data.data if isinstance(data, Data) and isinstance(data.data, dict) else {}
        summary = str(self.input_summary) if self.input_summary is not None else ""
        artifacts = self._artifact_rows()
        return Data(
            data={
                "rows": table.to_dict(orient="records"),
                "columns": [str(column) for column in table.columns],
                "row_count": row_count,
                "preview_rows": MAX_PREVIEW_ROWS,
                "artifacts": artifacts,
                "artifact_count": len(artifacts),
                "summary": summary or str(payload.get("operation") or ""),
                "operation": payload.get("operation"),
                "warnings": payload.get("warnings") or [],
            }
        )
