"""船期查询弹窗:按「船名 + 航次」查挂靠港与到港时间(数据源见 tracktool/vessels/)。"""
from __future__ import annotations

import re
from datetime import datetime

from PySide6.QtCore import QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..export import (
    SCHEDULE_COLUMNS, default_voyage_filename, export_voyage_csv, export_voyage_excel,
    export_voyage_json, port_call_row,
)
from ..models import ScheduleStatus, VoyageRecord
from ..vessels import SCHEDULE_ADAPTERS, ScheduleRunner
from . import styles
from .table_state import TableStateStore


_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?")
_DATE_COLUMNS = frozenset(range(4, 11))


def _schedule_sort_key(text: str, column: int) -> tuple[int, int, float, str]:
    """序号和日期按值排序,其余列按不区分大小写的文本排序;空值排后。"""
    value = text.strip()
    if not value:
        return (1, 1, 0.0, "")
    if column == 0 and value.isdigit():
        return (0, 0, float(value), "")
    if column in _DATE_COLUMNS:
        match = _ISO_DATE_RE.match(value)
        if match:
            try:
                dt = datetime(*(int(x or 0) for x in match.groups()))
            except ValueError:
                pass
            else:
                seconds = float(dt.toordinal() * 86400 + dt.hour * 3600 + dt.minute * 60)
                return (0, 0, seconds, value.casefold())
    return (0, 1, 0.0, value.casefold())


class _ScheduleTableItem(QTableWidgetItem):
    """用独立的排序键避免序号 10 排在 2 前、日期带状态文字时无法排序。"""

    def __init__(self, text: str, column: int):
        super().__init__(text or "—")
        self.setData(Qt.UserRole, _schedule_sort_key(text, column))

    def __lt__(self, other: QTableWidgetItem) -> bool:
        left, right = self.data(Qt.UserRole), other.data(Qt.UserRole)
        if isinstance(left, tuple) and isinstance(right, tuple):
            return left < right
        return super().__lt__(other)


class _QueryWorker(QThread):
    """后台取船期(两次 HTTP,别冻界面)。"""

    done = Signal(object)      # VoyageRecord
    failed = Signal(str)

    def __init__(self, adapter, vessel: str, voyage: str, parent=None):
        super().__init__(parent)
        self._adapter, self._vessel, self._voyage = adapter, vessel, voyage

    def run(self) -> None:  # noqa: D102
        try:
            rec = ScheduleRunner(self._adapter).run(self._vessel, self._voyage)
            self.done.emit(rec)
        except Exception as e:                     # noqa: BLE001
            self.failed.emit(str(e))


class _SuggestWorker(QThread):
    """后台取船名候选(自动补全)。走适配器的 suggest():浏览器型数据源用缓存,不会拉起 Chrome。"""

    done = Signal(str, list)   # (输入文本, [VesselRef])

    def __init__(self, adapter, text: str, parent=None):
        super().__init__(parent)
        self._adapter, self._text = adapter, text

    def run(self) -> None:  # noqa: D102
        try:
            self.done.emit(self._text, self._adapter.suggest(self._text))
        except Exception:                          # noqa: BLE001 - 补全失败静默
            self.done.emit(self._text, [])


class ScheduleDialog(QDialog):
    """船期查询:输入船名(可自动补全)+ 航次 → 挂靠港表 + 导出。"""

    def __init__(self, parent=None, settings: QSettings | None = None):
        super().__init__(parent)
        self.setWindowTitle("船期查询(按船名 + 航次)")
        self.resize(1040, 640)
        self.setMinimumSize(820, 480)
        self.setStyleSheet(styles.QSS)
        self._settings = settings or QSettings("ShipTrackingTool", "tracktool")
        self._record: VoyageRecord | None = None
        self._worker: _QueryWorker | None = None
        self._sug_worker: _SuggestWorker | None = None
        self._mono = QFont()
        self._mono.setFamilies(styles.MONO_FAMILIES)
        self._mono.setStyleHint(QFont.Monospace)
        self._mono.setPixelSize(13)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        title = QLabel(f"{styles.DECOR_CARD}船期查询 · 按船名 + 航次")
        title.setObjectName("cardTitle")
        root.addWidget(title)

        # ---- 输入区 ----
        card = QFrame()
        card.setObjectName("card")
        form = QHBoxLayout(card)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(10)

        self.cmb_source = QComboBox()
        for a in SCHEDULE_ADAPTERS:
            self.cmb_source.addItem(a.display_name, a.key)
        self.cmb_source.currentIndexChanged.connect(self._on_source_changed)
        form.addWidget(QLabel("数据源"))
        form.addWidget(self.cmb_source)

        self.inp_vessel = QComboBox()
        self.inp_vessel.setEditable(True)
        self.inp_vessel.setMinimumWidth(260)
        self.inp_vessel.setInsertPolicy(QComboBox.NoInsert)
        self.inp_vessel.setToolTip("输入船名(如 ZIM OPAL)或船代码(如 ZO4),会联想补全")
        form.addWidget(QLabel("船名"))
        form.addWidget(self.inp_vessel, 2)

        self.inp_voyage = QLineEdit()
        self.inp_voyage.setMaximumWidth(110)
        self.inp_voyage.setPlaceholderText("如 12")
        self.inp_voyage.setToolTip("航次号;留空表示查该船当前航次")
        form.addWidget(QLabel("航次"))
        form.addWidget(self.inp_voyage)

        self.btn_query = QPushButton("🔍 查询船期")
        self.btn_query.setObjectName("primarySmall")
        self.btn_query.clicked.connect(self._query)
        form.addWidget(self.btn_query)
        root.addWidget(card)

        # ---- 概要 ----
        self.lbl_summary = QLabel("输入船名后回车即可查询;航次留空则查当前航次。")
        self.lbl_summary.setObjectName("hint")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.lbl_summary)

        # ---- 挂靠港表工具栏 ----
        tools = QHBoxLayout()
        tools.addWidget(QLabel("搜索船期"))
        self.inp_schedule_search = QLineEdit()
        self.inp_schedule_search.setClearButtonEnabled(True)
        self.inp_schedule_search.setPlaceholderText("搜索港口、码头、航次、日期或备注;多个关键词用空格分隔")
        self.inp_schedule_search.setToolTip("在全部列中搜索;多个关键词需同时命中,字母不区分大小写")
        self.inp_schedule_search.textChanged.connect(self._apply_schedule_search)
        tools.addWidget(self.inp_schedule_search, 1)
        self.lbl_table_count = QLabel("共 0 个挂靠港")
        self.lbl_table_count.setObjectName("hint")
        tools.addWidget(self.lbl_table_count)
        root.addLayout(tools)

        # ---- 挂靠港表 ----
        self.table = QTableWidget(0, len(SCHEDULE_COLUMNS))
        self.table.setHorizontalHeaderLabels([c[0] for c in SCHEDULE_COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, Qt.AscendingOrder)
        header = self.table.horizontalHeader()
        header.setFixedHeight(36)
        header.setSectionsMovable(True)
        header.setSortIndicatorShown(True)
        header.setToolTip("点击表头切换升序 / 降序;拖动表头调整列顺序")
        header.sortIndicatorChanged.connect(self._apply_schedule_search)
        for i, (_name, width) in enumerate(SCHEDULE_COLUMNS):
            header.setSectionResizeMode(i, QHeaderView.Interactive)
            self.table.setColumnWidth(i, width)
        for i in (1, 3):
            header.setSectionResizeMode(i, QHeaderView.Stretch)
        self._schedule_table_state = TableStateStore(
            self.table, self._settings, "schedule"
        ).attach()
        root.addWidget(self.table, 1)

        # ---- 底部按钮 ----
        btns = QHBoxLayout()
        self.btn_excel = QPushButton("💾 导出 Excel")
        self.btn_excel.setObjectName("primarySmall")
        self.btn_excel.clicked.connect(lambda: self._export("xlsx"))
        self.btn_csv = QPushButton("导出 CSV")
        self.btn_csv.setObjectName("ghost")
        self.btn_csv.clicked.connect(lambda: self._export("csv"))
        self.btn_json = QPushButton("导出 JSON")
        self.btn_json.setObjectName("ghost")
        self.btn_json.clicked.connect(lambda: self._export("json"))
        self.btn_copy = QPushButton("📋 复制表格")
        self.btn_copy.setObjectName("ghost")
        self.btn_copy.setToolTip("TSV 复制,可直接粘进 Excel")
        self.btn_copy.clicked.connect(self._copy)
        self.btn_open = QPushButton("🌐 官网核查")
        self.btn_open.setObjectName("ghost")
        self.btn_open.clicked.connect(self._open_site)
        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("hint")
        btns.addWidget(self.lbl_status, 1)
        for b in (self.btn_copy, self.btn_open, self.btn_csv, self.btn_excel, self.btn_json):
            b.setEnabled(False)
            btns.addWidget(b)
        close_btn = QPushButton("关闭")
        close_btn.setObjectName("ghost")
        close_btn.clicked.connect(self.accept)
        btns.addWidget(close_btn)
        root.addLayout(btns)

        # 自动补全:输入停顿 500ms 后去搜船
        self._sug_timer = QTimer(self)
        self._sug_timer.setSingleShot(True)
        self._sug_timer.setInterval(500)
        self._sug_timer.timeout.connect(self._suggest)
        self.inp_vessel.editTextChanged.connect(lambda _t: self._sug_timer.start())
        self.inp_vessel.lineEdit().returnPressed.connect(self._query)
        self.inp_voyage.returnPressed.connect(self._query)

        first = SCHEDULE_ADAPTERS[0] if SCHEDULE_ADAPTERS else None
        if first:
            # 预填示例时不要触发"自动补全"(否则一打开窗口就发一次搜索请求)
            self.inp_vessel.blockSignals(True)
            self.inp_vessel.setCurrentText(first.example_vessel)
            self.inp_vessel.blockSignals(False)
            self.inp_voyage.setText(first.example_voyage)
        self._on_source_changed()          # 初始化提示与航次占位文案

    # ---------------------------------------------------------------- 适配器
    def _adapter(self):
        key = self.cmb_source.currentData()
        return next((a for a in SCHEDULE_ADAPTERS if a.key == key), SCHEDULE_ADAPTERS[0])

    def _on_source_changed(self) -> None:
        """切换数据源:更新提示(浏览器型要提醒会弹 Chrome)与航次输入提示。"""
        ad = self._adapter()
        self.inp_voyage.setPlaceholderText(ad.voyage_hint or "可留空")
        self.inp_voyage.setToolTip(f"航次:{ad.voyage_hint or '可留空'}")
        if ad.uses_browser:
            self.lbl_status.setText(
                f"{ad.display_name}:通过浏览器桥查询,首次会打开 Chrome 窗口(约 5~20 秒),请勿关闭;"
                f"船名补全用本地缓存(若为空,直接输入完整船名即可)"
            )
        else:
            self.lbl_status.setText(ad.help_text.splitlines()[0])
        self.cmb_source.setToolTip(ad.help_text)

    # ---------------------------------------------------------------- 补全
    def _suggest(self) -> None:
        text = self.inp_vessel.currentText().strip()
        if len(text) < 2:
            return
        self._sug_worker = _SuggestWorker(self._adapter(), text, self)
        self._sug_worker.done.connect(self._on_suggest)
        self._sug_worker.start()

    def _on_suggest(self, text: str, vessels: list) -> None:
        if text != self.inp_vessel.currentText().strip() or not vessels:
            return
        cur = self.inp_vessel.currentText()
        self.inp_vessel.blockSignals(True)
        self.inp_vessel.clear()
        for v in vessels:
            self.inp_vessel.addItem(str(v), v.name)      # data=船名,文本=「船名 (代码)」
        self.inp_vessel.setCurrentText(cur)              # 保持用户已输入的文本
        self.inp_vessel.blockSignals(False)
        self.inp_vessel.showPopup()

    # ---------------------------------------------------------------- 查询
    def _query(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        vessel = self.inp_vessel.currentText().strip()
        voyage = self.inp_voyage.text().strip()
        if not vessel:
            self.lbl_status.setText("请先填船名")
            return
        self.btn_query.setEnabled(False)
        self.lbl_status.setText(f"正在查询 {vessel} / {voyage or '当前航次'} …")
        self._worker = _QueryWorker(self._adapter(), vessel, voyage, self)
        self._worker.done.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _on_failed(self, msg: str) -> None:
        self.btn_query.setEnabled(True)
        self.lbl_status.setText(f"查询失败:{msg}")

    def _on_done(self, rec: VoyageRecord) -> None:
        self.btn_query.setEnabled(True)
        self._record = rec
        ok = rec.status == ScheduleStatus.OK
        self.lbl_status.setText(f"{rec.status.value} · {rec.message}" if rec.message
                                else rec.status.value)
        self.lbl_summary.setText(rec.summary() or "—")
        # 填充时暂停排序,避免每插入一行都重排;完成后恢复用户原来的排序方式。
        sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        for call in rec.port_calls:
            r = self.table.rowCount()
            self.table.insertRow(r)
            for c, text in enumerate(port_call_row(call)):
                item = _ScheduleTableItem(text, c)
                if c >= 4:
                    item.setFont(self._mono)
                if text:
                    item.setToolTip(text)
                self.table.setItem(r, c, item)
        self.table.setSortingEnabled(sorting)
        self._apply_schedule_search()
        for b in (self.btn_copy, self.btn_open, self.btn_csv, self.btn_excel, self.btn_json):
            b.setEnabled(ok and bool(rec.port_calls))
        if ok and rec.available_voyages:
            self.inp_voyage.setPlaceholderText("可查 " + "/".join(rec.available_voyages))

    def _apply_schedule_search(self, *_args) -> None:
        """仅过滤表格显示,不改变 _record;排序后重新套用,避免隐藏状态串行。"""
        terms = self.inp_schedule_search.text().casefold().split()
        visible = 0
        for row in range(self.table.rowCount()):
            row_text = "\t".join(
                item.text() for col in range(self.table.columnCount())
                if (item := self.table.item(row, col)) is not None
            ).casefold()
            matches = all(term in row_text for term in terms)
            self.table.setRowHidden(row, not matches)
            visible += int(matches)
        total = self.table.rowCount()
        self.lbl_table_count.setText(
            f"显示 {visible} / {total} 个挂靠港" if terms else f"共 {total} 个挂靠港"
        )

    # ---------------------------------------------------------------- 导出等
    def _export(self, kind: str) -> None:
        if not self._record:
            return
        if kind == "xlsx":
            path = export_voyage_excel(self._record, default_voyage_filename(self._record, "xlsx"))
        elif kind == "csv":
            path = export_voyage_csv(self._record, default_voyage_filename(self._record, "csv"))
        else:
            path = export_voyage_json(self._record, default_voyage_filename(self._record, "json"))
        self.lbl_status.setText(f"已导出:{path}")

    def _copy(self) -> None:
        if not self._record:
            return
        rows = ["\t".join(c[0] for c in SCHEDULE_COLUMNS)]
        for call in self._record.port_calls:
            rows.append("\t".join(port_call_row(call)))
        QGuiApplication.clipboard().setText("\n".join(rows))
        self.lbl_status.setText(f"已复制 {len(self._record.port_calls)} 行到剪贴板")

    def _open_site(self) -> None:
        if self._record and self._record.detail_url:
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            QDesktopServices.openUrl(QUrl(self._record.detail_url))

    # ---------------------------------------------------------------- 收尾
    def shutdown(self) -> None:
        """等后台线程收工(否则关窗时 QThread 还在跑,Qt 会告警)。"""
        for w in (self._worker, self._sug_worker):
            if w is not None and w.isRunning():
                w.wait(2000)

    def closeEvent(self, event) -> None:                       # noqa: N802 (Qt 命名)
        self._sug_timer.stop()
        self._schedule_table_state.save()
        self.shutdown()
        super().closeEvent(event)

    def accept(self) -> None:                                  # noqa: D102
        self._schedule_table_state.save()
        self.shutdown()
        super().accept()
