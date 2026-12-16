"""船期结果表的离线交互回归:搜索、排序、拖拽列次与完整字段映射。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from tracktool.export import SCHEDULE_COLUMNS, port_call_row
from tracktool.models import PortCall, ScheduleStatus, VoyageRecord
from tracktool.ui.schedule_dialog import ScheduleDialog


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


@pytest.fixture
def dialog(app, tmp_path):
    settings = QSettings(str(tmp_path / "schedule-table.ini"), QSettings.IniFormat)
    dlg = ScheduleDialog(settings=settings)
    yield dlg
    dlg.close()
    app.processEvents()


def _record() -> VoyageRecord:
    rec = VoyageRecord(
        status=ScheduleStatus.OK,
        vessel_name="TEST VESSEL",
        voyage_no="12",
    )
    rec.port_calls = [
        PortCall(
            seq=2, port_name="HAMBURG", port_code="DEHAM", terminal="EUROGATE",
            arrival="2026-09-15 08:00", berth="2026-09-15 09:00",
            departure="2026-09-16 10:00", doc_closing="2026-09-12 12:00",
            container_closing="2026-09-13 12:00", vgm_closing="2026-09-13 13:00",
            first_gate_in="2026-09-10 08:00", voyage_no="12", direction="E",
        ),
        PortCall(
            seq=10, port_name="SHANGHAI", port_code="CNSHA", terminal="YANGSHAN",
            arrival="2026-09-13 21:30", berth="2026-09-13 22:00",
            departure="2026-09-14 08:00", voyage_no="12", direction="E",
            remark="最新靠泊",
        ),
        PortCall(
            seq=1, port_name="SINGAPORE", port_code="SGSIN", terminal="PSA",
            arrival="2026-09-14 06:00", berth="2026-09-14 07:00",
            departure="2026-09-14 18:00", voyage_no="12", direction="E",
        ),
    ]
    return rec


def _visible_ports(dlg: ScheduleDialog) -> list[str]:
    return [
        dlg.table.item(row, 1).text()
        for row in range(dlg.table.rowCount())
        if not dlg.table.isRowHidden(row)
    ]


def _port_row(dlg: ScheduleDialog, port_name: str) -> int:
    return next(
        row for row in range(dlg.table.rowCount())
        if dlg.table.item(row, 1).text() == port_name
    )


def test_search_and_complete_columns(dialog: ScheduleDialog) -> None:
    rec = _record()
    dialog._on_done(rec)

    assert dialog.table.columnCount() == len(SCHEDULE_COLUMNS) == 14
    row = _port_row(dialog, "HAMBURG")
    actual = [dialog.table.item(row, col).text() for col in range(14)]
    assert actual == [text or "—" for text in port_call_row(rec.port_calls[0])]
    assert actual[5] == "2026-09-15 09:00", "靠泊应独立显示在第 6 列"
    assert actual[13] == "—", "备注不应被航向等字段错位覆盖"
    shanghai = _port_row(dialog, "SHANGHAI")
    assert dialog.table.item(shanghai, 13).text() == "最新靠泊"

    dialog.inp_schedule_search.setText("cnsha")
    assert _visible_ports(dialog) == ["SHANGHAI"]
    assert dialog.lbl_table_count.text() == "显示 1 / 3 个挂靠港"

    dialog.inp_schedule_search.setText("最新 靠泊")
    assert _visible_ports(dialog) == ["SHANGHAI"], "多个关键词应同时匹配全部列"

    dialog.inp_schedule_search.setText("2026-09-15")
    assert _visible_ports(dialog) == ["HAMBURG"], "日期和截止时间在搜索范围内"

    dialog.inp_schedule_search.setText("不存在的港口")
    assert _visible_ports(dialog) == []
    dialog.inp_schedule_search.clear()
    assert len(_visible_ports(dialog)) == 3
    assert dialog.lbl_table_count.text() == "共 3 个挂靠港"

    dialog._copy()
    copied = QApplication.clipboard().text().splitlines()
    assert len(copied[0].split("\t")) == 14
    assert all(len(line.split("\t")) == 14 for line in copied[1:])
    assert "2026-09-15 09:00" in copied[1]
    assert copied[2].endswith("最新靠泊")


def test_numeric_date_sort_and_filter_after_sort(dialog: ScheduleDialog) -> None:
    dialog._on_done(_record())
    assert dialog.table.isSortingEnabled()
    assert [dialog.table.item(row, 0).text() for row in range(3)] == ["1", "2", "10"]

    dialog.table.sortItems(0, Qt.DescendingOrder)
    assert [dialog.table.item(row, 0).text() for row in range(3)] == ["10", "2", "1"]

    dialog.table.sortItems(4, Qt.AscendingOrder)
    assert [dialog.table.item(row, 1).text() for row in range(3)] == [
        "SHANGHAI", "SINGAPORE", "HAMBURG",
    ], "到港时间应按日期值而非带状态的文字排序"

    dialog.inp_schedule_search.setText("CNSHA")
    dialog.table.sortItems(0, Qt.DescendingOrder)
    assert _visible_ports(dialog) == ["SHANGHAI"], "排序后搜索隐藏状态不应串到其他行"
    dialog.inp_schedule_search.clear()
    assert len(_visible_ports(dialog)) == 3


def test_drag_columns_and_original_record_untouched(dialog: ScheduleDialog) -> None:
    rec = _record()
    dialog._on_done(rec)
    header = dialog.table.horizontalHeader()
    assert header.sectionsMovable()

    header.moveSection(1, 3)
    assert header.visualIndex(1) == 3, "挂靠港列应能拖到新的视觉位置"
    dialog.table.sortItems(1, Qt.AscendingOrder)
    assert [dialog.table.item(row, 1).text() for row in range(3)] == [
        "HAMBURG", "SHANGHAI", "SINGAPORE",
    ]

    dialog.inp_schedule_search.setText("YANGSHAN")
    assert _visible_ports(dialog) == ["SHANGHAI"], "拖拽列次后仍应搜索全部逻辑列"
    assert [call.port_name for call in rec.port_calls] == ["HAMBURG", "SHANGHAI", "SINGAPORE"]
    assert [call.seq for call in rec.port_calls] == [2, 10, 1], "界面排序不得改动导出原始数据"
