"""查询总览、历史关注与数据源健康度控制台。"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTabWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..history import HistoryStore
from ..models import TrackStatus
from . import styles


class DashboardDialog(QDialog):
    def __init__(self, store: HistoryStore, on_watch_query: Callable[[list[str]], None] | None = None,
                 parent=None):
        super().__init__(parent)
        self.store = store
        self.on_watch_query = on_watch_query
        self.setWindowTitle("船期查询控制台 · 总览")
        self.resize(1100, 700)
        self.setMinimumSize(900, 560)
        self.setStyleSheet(styles.QSS)

        root = QVBoxLayout(self)
        title = QLabel("查询总览")
        title.setObjectName("cardTitle")
        root.addWidget(title)

        self.cards: dict[str, QLabel] = {}
        grid = QGridLayout()
        for index, (key, label) in enumerate((
            ("total", "跟踪票数"), ("arrived", "已到港"), ("scheduled", "在途"),
            ("transshipments", "中转票"), ("eta_changed", "ETA 变化"), ("errors", "异常"),
        )):
            card = QFrame()
            card.setObjectName("card")
            lay = QVBoxLayout(card)
            name = QLabel(label)
            name.setObjectName("hint")
            value = QLabel("0")
            value.setStyleSheet("font-size: 24px; font-weight: 700;")
            lay.addWidget(name)
            lay.addWidget(value)
            grid.addWidget(card, index // 3, index % 3)
            self.cards[key] = value
        root.addLayout(grid)

        self.tabs = QTabWidget()
        self.history_tab = self._build_history_tab()
        self.watch_tab = self._build_watch_tab()
        self.health_tab = self._build_health_tab()
        self.tabs.addTab(self.history_tab, "查询历史")
        self.tabs.addTab(self.watch_tab, "关注列表")
        self.tabs.addTab(self.health_tab, "数据源健康度")
        self.tabs.currentChanged.connect(self.refresh)
        root.addWidget(self.tabs, 1)

        bottom = QHBoxLayout()
        self.lbl_cache = QLabel("")
        self.lbl_cache.setObjectName("hint")
        bottom.addWidget(self.lbl_cache, 1)
        refresh_btn = QPushButton("刷新统计")
        refresh_btn.setObjectName("ghost")
        refresh_btn.clicked.connect(self.refresh)
        bottom.addWidget(refresh_btn)
        close_btn = QPushButton("关闭")
        close_btn.setObjectName("ghost")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)
        self.refresh()

    @staticmethod
    def _table(headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        return table

    def _build_history_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        filters = QHBoxLayout()
        self.inp_filter = QLineEdit()
        self.inp_filter.setPlaceholderText("按单号、船名航次或最新地点筛选")
        self.inp_filter.textChanged.connect(self.refresh_history)
        self.cmb_status = QComboBox()
        self.cmb_status.addItem("全部状态", "")
        for status in TrackStatus:
            self.cmb_status.addItem(status.value, status.value)
        self.cmb_status.currentIndexChanged.connect(self.refresh_history)
        filters.addWidget(self.inp_filter, 1)
        filters.addWidget(self.cmb_status)
        lay.addLayout(filters)
        self.tbl_history = self._table(
            ["查询时间", "单号", "船司", "状态", "最新动态", "最新地点", "ETA", "耗时"]
        )
        lay.addWidget(self.tbl_history, 1)
        return tab

    def _build_watch_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        self.tbl_watch = self._table(["单号", "船司标识", "备注", "关注时间"])
        lay.addWidget(self.tbl_watch, 1)
        buttons = QHBoxLayout()
        query_btn = QPushButton("重新查询关注列表")
        query_btn.setObjectName("primarySmall")
        query_btn.clicked.connect(self._query_watch)
        remove_btn = QPushButton("移除选中关注")
        remove_btn.setObjectName("ghost")
        remove_btn.clicked.connect(self._remove_watch)
        buttons.addWidget(query_btn)
        buttons.addWidget(remove_btn)
        buttons.addStretch(1)
        lay.addLayout(buttons)
        return tab

    def _build_health_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        self.tbl_health = self._table(
            ["船司", "查询数", "成功率", "平均耗时", "缓存命中", "失败", "429", "403"]
        )
        lay.addWidget(self.tbl_health, 1)
        return tab

    def refresh(self, *_args) -> None:
        summary = self.store.summary()
        for key, value in summary.items():
            self.cards[key].setText(str(value))
        cache = self.store.cache_summary()
        queries, hits = cache["queries"], cache["cache_hits"]
        hit_rate = hits / queries * 100 if queries else 0
        self.lbl_cache.setText(
            f"缓存 {hits}/{queries} 次 ({hit_rate:.1f}%) · 平均查询 {cache['avg_duration_ms']} ms"
        )
        self.refresh_history()
        self.refresh_watchlist()
        self.refresh_health()

    def refresh_history(self, *_args) -> None:
        rows = self.store.history(
            limit=300, text=self.inp_filter.text().strip(), status=self.cmb_status.currentData()
        )
        self.tbl_history.setRowCount(0)
        for item in rows:
            row = self.tbl_history.rowCount()
            self.tbl_history.insertRow(row)
            values = [
                item["queried_at"].replace("T", " ")[:19], item["query_id"], item["source_name"],
                item["status"], item["latest_status"], item["latest_location"], item["eta"],
                f"{item['duration_ms']} ms" if not item["cache_hit"] else "缓存",
            ]
            for col, value in enumerate(values):
                self.tbl_history.setItem(row, col, QTableWidgetItem(str(value or "—")))

    def refresh_watchlist(self) -> None:
        rows = self.store.watchlist()
        self.tbl_watch.setRowCount(0)
        for item in rows:
            row = self.tbl_watch.rowCount()
            self.tbl_watch.insertRow(row)
            for col, key in enumerate(("query_id", "source_key", "note", "created_at")):
                self.tbl_watch.setItem(row, col, QTableWidgetItem(item[key] or "—"))

    def refresh_health(self) -> None:
        rows = self.store.health()
        self.tbl_health.setRowCount(0)
        for item in rows:
            row = self.tbl_health.rowCount()
            self.tbl_health.insertRow(row)
            rate = item["successes"] / item["queries"] * 100 if item["queries"] else 0
            values = [
                item["source_name"], item["queries"], f"{rate:.1f}%",
                f"{item['avg_duration_ms']} ms", item["cache_hits"], item["errors"],
                item["rate_limits"], item["access_denied"],
            ]
            for col, value in enumerate(values):
                self.tbl_health.setItem(row, col, QTableWidgetItem(str(value)))

    def _query_watch(self) -> None:
        ids = [row["query_id"] for row in self.store.watchlist()]
        if not ids:
            QMessageBox.information(self, "关注列表", "还没有关注任何单号。")
            return
        if self.on_watch_query:
            self.on_watch_query(ids)
            self.accept()

    def _remove_watch(self) -> None:
        row = self.tbl_watch.currentRow()
        if row < 0:
            return
        query_id = self.tbl_watch.item(row, 0).text()
        source_key = self.tbl_watch.item(row, 1).text()
        self.store.remove_watch(query_id, source_key)
        self.refresh()
