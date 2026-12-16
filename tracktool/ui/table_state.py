"""结果表的列顺序、列宽和排序方式持久化。"""
from __future__ import annotations

import hashlib

from PySide6.QtCore import QByteArray, QObject, QSettings, QTimer, Qt
from PySide6.QtWidgets import QTableWidget


def _int_value(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class TableStateStore(QObject):
    """一张表的状态存储;列定义变化时使用新键,旧配置自然失效。"""

    def __init__(self, table: QTableWidget, settings: QSettings, name: str):
        super().__init__(table)
        self._table = table
        self._settings = settings
        columns = [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())]
        digest = hashlib.sha256("\x1f".join(columns).encode("utf-8")).hexdigest()[:12]
        self._key = f"ui/tables/{name}-{digest}"
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.save)

    def attach(self) -> "TableStateStore":
        """在表格初始宽度、拉伸列和默认排序设置完成后调用。"""
        self.restore()
        header = self._table.horizontalHeader()
        header.sectionMoved.connect(self.schedule_save)
        header.sectionResized.connect(self.schedule_save)
        header.sortIndicatorChanged.connect(self.schedule_save)
        return self

    def schedule_save(self, *_args) -> None:
        """拖动列宽会连续发信号,合并写入避免频繁访问注册表或配置文件。"""
        self._timer.start()

    def save(self) -> None:
        self._timer.stop()
        header = self._table.horizontalHeader()
        self._settings.setValue(f"{self._key}/header", header.saveState())
        self._settings.setValue(f"{self._key}/sort_column", header.sortIndicatorSection())
        self._settings.setValue(f"{self._key}/sort_order", header.sortIndicatorOrder().value)
        self._settings.sync()

    def restore(self) -> bool:
        raw = self._settings.value(f"{self._key}/header")
        if isinstance(raw, QByteArray):
            state = raw
        elif isinstance(raw, (bytes, bytearray)):
            state = QByteArray(bytes(raw))
        else:
            return False
        header = self._table.horizontalHeader()
        if state.isEmpty() or not header.restoreState(state):
            return False

        column = _int_value(self._settings.value(f"{self._key}/sort_column"), -1)
        order_value = _int_value(
            self._settings.value(f"{self._key}/sort_order"), Qt.AscendingOrder.value
        )
        order = Qt.DescendingOrder if order_value == Qt.DescendingOrder.value else Qt.AscendingOrder
        if 0 <= column < self._table.columnCount():
            self._table.sortItems(column, order)
        return True
