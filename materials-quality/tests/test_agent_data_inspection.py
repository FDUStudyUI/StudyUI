import json

from materials_quality.agent.data_inspection import inspect_file


def test_user_named_csv_reports_structure_without_numeric_rows(tmp_path):
    file = tmp_path / "measurements.csv"
    file.write_text("time;signal\n1.25;99.75\n2.5;98.5\n", encoding="utf-8")
    result = inspect_file(str(file))
    assert result["delimiter"] == ";"
    assert result["rows"] == 3
    block = result["numeric_blocks"][0]
    assert (block["start_row"], block["end_row"], block["nonempty_numeric_cells_per_row"]) == (2, 3, 2)
    assert block["first_column_order"]["strictly_increasing"] is True
    assert [cell["label"] for cell in result["first_row_text_labels"]] == ["time", "signal"]
    assert "99.75" not in json.dumps(result)


def test_bam_lis_inspection_reports_sections_headers_units_and_row_counts_only(tmp_path):
    file = tmp_path / "Tensile_A_02.lis"
    file.write_bytes(
        "BAM 5.2 Prüfung\r\n"
        "[Daten]\r\n"
        "Zeit\tWeg\tKraft\tDehnung\tSpannung\r\n"
        "sec\tmm\tkN\t%\tMPa\r\n"
        "0,10\t0,00\t0,00\t0,000\t0,0\r\n"
        "0,20\t0,01\t0,25\t0,001\t12,34\r\n"
        "0,30\t0,02\t0,50\t0,002\t24,68\r\n".encode("cp1252")
    )
    result = inspect_file(str(file))
    assert result["format"] == ".lis"
    assert result["encoding"] == "cp1252"
    assert result["delimiter"] == "\t"
    section = result["table_sections"][0]
    assert section["section"] == "Daten"
    assert section["headers"] == ["Zeit", "Weg", "Kraft", "Dehnung", "Spannung"]
    assert section["units"] == ["sec", "mm", "kN", "%", "MPa"]
    assert section["data_rows"] == 3
    assert section["first_column_order"]["strictly_increasing"] is True
    serialized = json.dumps(result, ensure_ascii=False)
    assert "12,34" not in serialized
    assert "24,68" not in serialized


def test_numeric_block_reports_nonmonotonic_order_without_values(tmp_path):
    file = tmp_path / "series.csv"
    file.write_text("x,y\n1.25,9.75\n1.25,8.75\n0.5,7.75\n", encoding="utf-8")
    result = inspect_file(file)
    order = result["numeric_blocks"][0]["first_column_order"]
    assert order == {
        "checked_rows": 3,
        "strictly_increasing": False,
        "strictly_decreasing": False,
        "adjacent_equal_count": 1,
    }
    assert "9.75" not in json.dumps(result)


def test_mixed_first_measurement_row_does_not_expose_text_identifiers(tmp_path):
    file = tmp_path / "raw.csv"
    file.write_text("private-sample;1.5\nother-sample;2.5\n", encoding="utf-8")
    result = inspect_file(str(file))
    assert result["first_row_text_labels"] == []
    assert "private-sample" not in json.dumps(result)


def test_workbook_inspection_reports_sheet_metadata_and_hash(tmp_path):
    import openpyxl

    file = tmp_path / "raw.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "DSC"
    sheet.append(["temperature", "heat flow"])
    sheet.append([20, 0.125])
    book.save(file)
    result = inspect_file(str(file))
    assert len(result["sha256"]) == 64
    assert result["sheets"][0]["name"] == "DSC"
    assert result["sheets"][0]["rows"] == 2
    assert "0.125" not in json.dumps(result)


def test_sparse_group_labels_are_reported_without_measurements(tmp_path):
    import openpyxl

    file = tmp_path / "groups.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["group", "strength"])
    sheet.append(["grade", "MPa"])
    for i in range(300):
        sheet.append([f"G{i // 100}" if i % 100 == 0 else None, i + 0.25])
    book.save(file)
    info = inspect_file(str(file))
    sparse = info["sheets"][0]["sparse_text_columns_after_first_two_rows"]
    assert sparse == [{"column": 1, "nonempty_text_cells": 3, "rows": [3, 103, 203], "uniform_spacing": 100}]
    assert "299.25" not in json.dumps(info)


def test_adjacent_numeric_pair_coverage_is_metadata_not_measurement_values(tmp_path):
    import openpyxl

    file = tmp_path / "curves.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["temperature", "heat flow"])
    sheet.append([20, None])
    sheet.append([30, 0.1234])
    sheet.append([40, 0.2345])
    book.save(file)
    pair = inspect_file(str(file))["sheets"][0]["adjacent_numeric_pairs"][0]
    assert pair["columns"] == [1, 2]
    assert pair["first_row"] == 3 and pair["last_row"] == 4
    assert pair["paired_finite_rows"] == 2 and pair["contiguous"] is True
    assert "0.1234" not in json.dumps(pair)
