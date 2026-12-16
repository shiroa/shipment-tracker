"""主窗口货物跟踪结果表的离线交互回归。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["TRACKTOOL_THEME"] = "marine"

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from tracktool.models import ContainerInfo, TrackRecord, TrackStatus
from tracktool.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


@pytest.fixture
def window(app, tmp_path):
    settings = QSettings(str(tmp_path / "main-table.ini"), QSettings.IniFormat)
    win = MainWindow(settings=settings)
    yield win
    win.close()
    app.processEvents()


def _records() -> list[TrackRecord]:
    return [
        TrackRecord(
            query_id="SNKO0002", source_key="sitc", source_name="新海丰 SITC",
            status=TrackStatus.OK_SCHEDULED, vessel_voyage="SITC XINGDE / 2620S",
            eta="2026-09-15 08:00", etd="2026-09-01 10:00",
            pol="TOKYO", pod="SHANGHAI", message="预计抵港",
            containers=[ContainerInfo(number="TIIU0000001")],
        ),
        TrackRecord(
            query_id="MEDU0010", source_key="msc", source_name="地中海航运 MSC",
            status=TrackStatus.OK_ARRIVED, vessel_voyage="MSC SONIA / QB636W",
            eta="2026-09-13 21:30", etd="2026-08-20 09:00",
            pol="LE HAVRE", pod="SHANGHAI", message="经 SINGAPORE 中转",
            containers=[ContainerInfo(number="MSCU0000001")],
        ),
        TrackRecord(
            query_id="ZIMU0001", source_key="zim", source_name="以星航运 ZIM",
            status=TrackStatus.ERROR, vessel_voyage="ZIM OPAL / 12",
            eta="", etd="2026-08-14 05:00", pol="SAVANNAH", pod="SHANGHAI",
            message="访问控制",
        ),
    ]


def _populate(win: MainWindow) -> list[TrackRecord]:
    records = _records()
    for rec in records:
        win._on_record(rec)
    return records


def _visible_ids(win: MainWindow) -> list[str]:
    return [
        win.table.item(row, 2).text()
        for row in range(win.table.rowCount())
        if not win.table.isRowHidden(row)
    ]


def _row_for_id(win: MainWindow, query_id: str) -> int:
    return next(
        row for row in range(win.table.rowCount())
        if win.table.item(row, 2).text() == query_id
    )


def _select_status(win: MainWindow, status: TrackStatus | None) -> None:
    value = status.value if status is not None else None
    win.cmb_filter.setCurrentIndex(win.cmb_filter.findData(value))


def test_search_combines_with_status_filter(window: MainWindow) -> None:
    _populate(window)
    assert window.table.isSortingEnabled()
    assert window.lbl_result_count.text() == "共 3 票"
    assert _visible_ids(window) == ["MEDU0010", "SNKO0002", "ZIMU0001"]

    window.inp_result_search.setText("medu")
    assert _visible_ids(window) == ["MEDU0010"]
    assert window.lbl_result_count.text() == "显示 1 / 3 票"

    window.inp_result_search.setText("singapore 中转")
    assert _visible_ids(window) == ["MEDU0010"], "多关键词应能匹配备注且忽略大小写"

    window.inp_result_search.clear()
    _select_status(window, TrackStatus.OK_ARRIVED)
    assert _visible_ids(window) == ["MEDU0010"]

    window.inp_result_search.setText("snko")
    assert _visible_ids(window) == [], "关键词和状态筛选应同时生效"
    _select_status(window, TrackStatus.OK_SCHEDULED)
    assert _visible_ids(window) == ["SNKO0002"]

    window.inp_result_search.clear()
    _select_status(window, None)
    assert len(_visible_ids(window)) == 3
    assert window.lbl_result_count.text() == "共 3 票"


def test_sort_copy_and_detail_keep_record_identity(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = _populate(window)

    window.table.sortItems(0, Qt.AscendingOrder)
    assert _visible_ids(window) == ["MEDU0010", "SNKO0002", "ZIMU0001"], (
        "到港时间应按日期排序,空时间排在最后"
    )

    window.table.sortItems(2, Qt.DescendingOrder)
    assert _visible_ids(window) == ["ZIMU0001", "SNKO0002", "MEDU0010"]
    assert [rec.query_id for rec in records] == ["SNKO0002", "MEDU0010", "ZIMU0001"], (
        "界面排序不得改动原始导出记录"
    )

    row = _row_for_id(window, "MEDU0010")
    window.table.selectRow(row)
    window._copy_selected()
    copied = QApplication.clipboard().text().split("\t")
    assert copied[2] == "MEDU0010", "排序后复制必须仍取当前行的记录"
    assert copied[9] == "MSCU0000001"

    seen = []

    class FakeDetailDialog:
        def __init__(self, rec, parent=None):
            seen.append(rec)

        def exec(self):
            return 0

    monkeypatch.setattr("tracktool.ui.main_window.DetailDialog", FakeDetailDialog)
    window.table.selectRow(_row_for_id(window, "SNKO0002"))
    window._show_detail()
    assert seen == [records[0]], "排序后详情不得打开其他单号"

    window.inp_result_search.setText("MEDU")
    window.table.sortItems(2, Qt.AscendingOrder)
    assert _visible_ids(window) == ["MEDU0010"], "排序后筛选状态不应串行"


def test_drag_columns_theme_refresh_and_search(window: MainWindow) -> None:
    _populate(window)
    header = window.table.horizontalHeader()
    assert header.sectionsMovable()
    header.moveSection(1, 3)
    assert header.visualIndex(1) == 3

    window.table.sortItems(2, Qt.DescendingOrder)
    window._apply_theme()
    for row in range(window.table.rowCount()):
        rec = window._record_for_row(row)
        assert rec is not None
        assert window.table.item(row, 2).text() == rec.query_id, "换主题不得破坏行记录映射"
        assert rec.status.value in window.table.item(row, 1).text()

    window.inp_result_search.setText("TIIU0000001")
    assert _visible_ids(window) == ["SNKO0002"], "拖拽列次后仍应能搜索箱号"
    window.inp_result_search.clear()
    window._copy_rows(list(range(window.table.rowCount())))
    copied_ids = [line.split("\t")[2] for line in QApplication.clipboard().text().splitlines()]
    assert copied_ids == _visible_ids(window), "复制全部应按当前表格行复制正确记录"
