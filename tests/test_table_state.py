"""两个结果表的布局与排序状态持久化回归(全部使用临时 QSettings)。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["TRACKTOOL_THEME"] = "marine"

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tracktool.ui.main_window import MainWindow
from tracktool.ui.schedule_dialog import ScheduleDialog


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


def _settings(path) -> QSettings:
    return QSettings(str(path), QSettings.IniFormat)


def test_main_table_state_saved_and_restored(app, tmp_path) -> None:
    path = tmp_path / "main-state.ini"
    first = MainWindow(settings=_settings(path))
    header = first.table.horizontalHeader()
    header.moveSection(2, 0)
    header.resizeSection(2, 234)
    first.table.sortItems(0, Qt.DescendingOrder)
    QTest.qWait(350)  # 不关闭窗口,验证连续操作后的延迟自动保存

    second = MainWindow(settings=_settings(path))
    restored = second.table.horizontalHeader()
    assert restored.visualIndex(2) == 0, "重启后应恢复单号列的视觉位置"
    assert second.table.columnWidth(2) == 234, "重启后应恢复列宽"
    assert restored.sortIndicatorSection() == 0
    assert restored.sortIndicatorOrder() == Qt.DescendingOrder

    first.close()
    second.close()
    app.processEvents()


def test_schedule_table_state_saved_and_restored(app, tmp_path) -> None:
    path = tmp_path / "schedule-state.ini"
    first = ScheduleDialog(settings=_settings(path))
    header = first.table.horizontalHeader()
    header.moveSection(1, 4)
    header.resizeSection(2, 177)
    first.table.sortItems(4, Qt.DescendingOrder)
    first.accept()  # 对话框可能走 accept 而非 closeEvent,两条路径都应保存

    second = ScheduleDialog(settings=_settings(path))
    restored = second.table.horizontalHeader()
    assert restored.visualIndex(1) == 4, "重启后应恢复挂靠港列的视觉位置"
    assert second.table.columnWidth(2) == 177
    assert restored.sortIndicatorSection() == 4
    assert restored.sortIndicatorOrder() == Qt.DescendingOrder

    second.close()
    app.processEvents()


def test_invalid_state_falls_back_to_default(app, tmp_path) -> None:
    path = tmp_path / "invalid-state.ini"
    settings = _settings(path)
    first = MainWindow(settings=settings)
    key = first._result_table_state._key
    first.close()
    settings.setValue(f"{key}/header", "not-a-valid-header-state")
    settings.sync()

    second = MainWindow(settings=_settings(path))
    header = second.table.horizontalHeader()
    assert header.visualIndex(2) == 2
    assert header.sortIndicatorSection() == 2, "无效配置应保留默认的单号升序"
    assert header.sortIndicatorOrder() == Qt.AscendingOrder
    second.close()
    app.processEvents()
