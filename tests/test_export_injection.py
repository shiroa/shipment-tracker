"""不可信站点字段的 Excel/CSV 公式注入防护回归。"""
from __future__ import annotations

import csv

from openpyxl import load_workbook

from tracktool.export import export_csv, export_excel, export_voyage_csv, export_voyage_excel
from tracktool.models import PortCall, TrackRecord, VoyageRecord


def test_tracking_export_neutralizes_formulas(tmp_path) -> None:
    rec = TrackRecord(query_id="TEST", source_key="audit", pol="=1+1", etd="+2", message="@cmd")
    xlsx = export_excel([rec], tmp_path / "tracking.xlsx")
    wb = load_workbook(xlsx, data_only=False)
    try:
        ws = wb.active
        assert ws.cell(row=2, column=7).value == "=1+1"
        assert ws.cell(row=2, column=7).data_type == "s"
        assert all(cell.data_type != "f" for row in ws.iter_rows() for cell in row)
    finally:
        wb.close()

    path = export_csv([rec], tmp_path / "tracking.csv")
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert rows[1][6] == "'=1+1"
    assert rows[1][7] == "'+2"
    assert rows[1][10] == "'@cmd"


def test_voyage_export_neutralizes_formulas(tmp_path) -> None:
    rec = VoyageRecord(vessel_name="=1+1", query_vessel="=1+1", source_name="测试源")
    rec.port_calls.append(PortCall(seq=1, port_name="+2", remark="-3"))
    xlsx = export_voyage_excel(rec, tmp_path / "schedule.xlsx")
    wb = load_workbook(xlsx, data_only=False)
    try:
        ws = wb.active
        assert ws["A1"].data_type == "s"
        assert all(cell.data_type != "f" for row in ws.iter_rows() for cell in row)
    finally:
        wb.close()

    path = export_voyage_csv(rec, tmp_path / "schedule.csv")
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert rows[0][0].startswith("'=")
    assert rows[4][1] == "'+2"
    assert rows[4][-1] == "'-3"
