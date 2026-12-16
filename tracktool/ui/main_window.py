"""主窗口:数据源选择、单号输入、批量查询、结果表格、导出。"""
from __future__ import annotations

import math
import os
import re
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPropertyAnimation, QRectF, QSettings, QTimer, QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices, QFont, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, export as exp
from ..adapters import ADAPTERS
from ..adapters.base import QueryRunner
from ..history import HistoryStore
from ..inputs import parse_ids, read_ids_file
from ..models import TrackRecord, TrackStatus
from ..router import DISABLED, RouterRunner, identify
from . import styles
from .dashboard_dialog import DashboardDialog
from .detail_dialog import DetailDialog
from .table_state import TableStateStore
from .worker import QueryWorker

_COLUMNS = ["到港时间", "状态", "单号", "承运人", "船名/航次", "航线/航程", "装港", "开船时间", "卸港/到港码头", "箱号", "备注"]
# 列名 → 索引:所有"按列"的特殊处理都从这里取,避免挪动一列就要改一堆魔法数字
_COL = {name: i for i, name in enumerate(_COLUMNS)}
# 用等宽字体渲染的列(单号 / 开船 / 到港 / 箱号)——数字对齐更有科技感
_MONO_COLS = {_COL["单号"], _COL["开船时间"], _COL["到港时间"], _COL["箱号"]}
# 用状态色强调的列(到港时间)——现位于第一列
_ETA_COL = _COL["到港时间"]
# 状态列(带圆点与底色)
_STATUS_COL = _COL["状态"]
# 自适应拉宽的列(装港 / 卸港)
_STRETCH_COLS = (_COL["装港"], _COL["卸港/到港码头"])
# 各列初始宽度(与 _COLUMNS 同序)
_WIDTHS = [150, 118, 180, 140, 190, 110, 220, 150, 220, 200, 220]
# 单号数量超过此值时先确认再查(避免误粘贴导致上万次请求 + 界面长时间无响应)
_BULK_WARN_COUNT = 500
# 输入卡是否也加投影:实测"有投影 4.36ms / 无投影 1.62ms 每次按键"(+170%,但绝对值远低于可感知阈值)。
# 低配机 / 远程桌面下若觉得输入发涩,把它置 False 即可让输入卡不带投影(其余两张卡不受影响)。
_SHADOW_ON_INPUT_CARD = True

_ASSETS = Path(__file__).parent / "assets"
_RECORD_ROLE = Qt.UserRole.value + 1
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?")
_DATE_COLS = frozenset((_ETA_COL, _COL["开船时间"]))
_STATUS_SORT = {
    TrackStatus.OK_ARRIVED.value: 0,
    TrackStatus.OK_SCHEDULED.value: 1,
    TrackStatus.NO_ARRIVAL.value: 2,
    TrackStatus.NOT_FOUND.value: 3,
    TrackStatus.ERROR.value: 4,
}


def _track_sort_key(text: str, column: int) -> tuple[int, int, float, str]:
    """日期和状态按业务值排序,其余列按文本排序;空值排后。"""
    value = text.strip()
    if not value:
        return (1, 1, 0.0, "")
    if column == _STATUS_COL:
        return (0, 0, float(_STATUS_SORT.get(value, 99)), value)
    if column in _DATE_COLS:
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


class _TrackTableItem(QTableWidgetItem):
    """绑定原始记录,避免排序或拖列后详情、复制和主题刷新串行。"""

    def __init__(self, rec: TrackRecord, column: int, text: str):
        super().__init__(text)
        self.setData(Qt.UserRole, _track_sort_key(text, column))
        self.setData(_RECORD_ROLE, rec)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        left, right = self.data(Qt.UserRole), other.data(Qt.UserRole)
        if isinstance(left, tuple) and isinstance(right, tuple):
            return left < right
        return super().__lt__(other)


class _TrackingMascotWidget(QWidget):
    """Q 版小船查询动画:上下浮动 + 左右轻摇摆,由外部 QTimer 驱动 step。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pm_search = QPixmap(str(_ASSETS / "tracking_search.png"))
        self._pm_fail = QPixmap(str(_ASSETS / "tracking_fail.png"))
        self._pm = self._pm_search
        self.step = 0
        self.setFixedSize(210, 160)

    def set_fail(self, fail: bool) -> None:
        """整批全失败时换成「查询未完成」。"""
        self._pm = self._pm_fail if fail else self._pm_search
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.Antialiasing)
        t = self.step * 0.45
        bob = math.sin(t) * 7          # 上下浮动
        tilt = math.sin(t) * 5         # 左右摇摆(度)
        pm = self._pm
        if pm.isNull():
            return
        w = 140.0
        h = w * pm.height() / pm.width()
        p.translate(self.width() / 2, self.height() / 2 + bob)
        p.rotate(tilt)
        p.drawPixmap(QRectF(-w / 2, -h / 2, w, h), pm, QRectF(pm.rect()))


class MainWindow(QWidget):
    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.setWindowTitle(f"船期跟踪台 v{__version__} · 多源货物跟踪")
        self.resize(1280, 760)
        self.setMinimumSize(1024, 640)
        # QSS 统一在 app 级套用(main.py / render_preview.py);独立弹窗(DetailDialog)自带一份

        self._worker: QueryWorker | None = None
        self._records: list[TrackRecord] = []
        self._closing = False          # 是否已进入"等后台线程退出后再关窗"状态
        self._closing_since = 0.0      # 进入该状态的时刻(用于忽略误双击关闭)
        self._output_dir = Path(__file__).resolve().parent.parent.parent / "output"
        self._settings = settings or QSettings("ShipTrackingTool", "tracktool")
        self._history = HistoryStore()
        self._history_warned = False

        # 等宽字体(单号/箱号/时间列),字体族由当前主题提供,字号与 QSS 的 13px 对齐
        self._mono_font = QFont()
        self._mono_font.setFamilies(styles.MONO_FAMILIES)
        self._mono_font.setStyleHint(QFont.Monospace)
        self._mono_font.setPixelSize(13)

        # 主题:环境变量 TRACKTOOL_THEME 优先;否则应用界面里记住的选择
        if not os.environ.get("TRACKTOOL_THEME"):
            saved_theme = str(self._settings.value("ui/theme", "") or "")
            if saved_theme and saved_theme != styles.THEME:
                styles.set_theme(saved_theme)

        # 主题切换时需要刷新引用/文案的控件,建 UI 时收集
        self._card_titles: list[tuple[QLabel, str]] = []   # (标题标签, 不含装饰符的原文)
        self._cards: list[QFrame] = []                     # 带投影的卡片

        self._build_ui()
        self._fill_adapter_combo()
        self._update_ui_state(False)

    # ---------------------------------------------------------------- UI 搭建
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 顶栏 ----
        header = QFrame()
        header.setObjectName("headerBar")
        header.setFixedHeight(72)
        h = QHBoxLayout(header)
        h.setContentsMargins(24, 0, 24, 0)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        self.lbl_title = QLabel(f"{styles.DECOR_TITLE} 船期跟踪台".strip())
        self.lbl_title.setObjectName("pageTitle")
        sub = QLabel("多数据源 · 批量查询 · 预计到港一目了然")
        sub.setObjectName("pageSub")
        title_box.addWidget(self.lbl_title)
        title_box.addWidget(sub)
        h.addLayout(title_box)
        h.addStretch(1)

        self.btn_dashboard = QPushButton("📊 总览")
        self.btn_dashboard.setObjectName("ghost")
        self.btn_dashboard.setToolTip("查询总览、历史关注和数据源健康度")
        self.btn_dashboard.clicked.connect(self._open_dashboard)
        h.addWidget(self.btn_dashboard)

        # 船期查询(按船名 + 航次,与"按单号查货"是两条独立的查询链路)
        self.btn_schedule = QPushButton("🚢 船期查询")
        self.btn_schedule.setObjectName("ghost")
        self.btn_schedule.setToolTip("按「船名 + 航次」查挂靠港与到港时间(独立于左侧的单号查询)")
        self.btn_schedule.clicked.connect(self._open_schedule_dialog)
        h.addWidget(self.btn_schedule)

        h.addSpacing(12)

        # 主题切换(即切即换,选择写入 QSettings 记住)
        self.cmb_theme = QComboBox()
        self.cmb_theme.setObjectName("themePicker")
        self.cmb_theme.setToolTip("切换界面风格")
        for key, (_mod, label) in styles.THEMES.items():
            self.cmb_theme.addItem(label, key)
        self.cmb_theme.setCurrentIndex(list(styles.THEMES).index(styles.THEME))
        self.cmb_theme.currentIndexChanged.connect(self._switch_theme)
        h.addWidget(self.cmb_theme)
        h.addSpacing(12)

        self.lbl_summary = QLabel("")
        self.lbl_summary.setObjectName("summaryChip")
        self.lbl_summary.setVisible(False)
        h.addWidget(self.lbl_summary)
        root.addWidget(header)

        # 顶栏下方的霓虹光带(纯装饰:青 → 蓝 → 紫渐变)
        accent_line = QFrame()
        accent_line.setObjectName("accentLine")
        accent_line.setFixedHeight(2)
        root.addWidget(accent_line)

        # ---- 主体 ----
        body = QHBoxLayout()
        body.setContentsMargins(14, 14, 14, 14)
        body.setSpacing(14)

        left = self._build_left_panel()
        right = self._build_right_panel()

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([360, 900])
        splitter.setHandleWidth(6)
        splitter.setStyleSheet(
            "QSplitter::handle { background: transparent; }"
        )
        body.addWidget(splitter, 1)
        root.addLayout(body, 1)

        # ---- 底部状态区 ----
        bottom = QWidget()
        bl = QHBoxLayout(bottom)
        bl.setContentsMargins(14, 0, 14, 12)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setFixedHeight(10)
        self.progress.setTextVisible(False)   # 百分比文字会压在渐变上,进度看右侧文字即可
        self.lbl_progress = QLabel("就绪")
        self.lbl_progress.setStyleSheet(f"color: {styles.TEXT_DIM}; background: transparent; font-size: 12px;")
        self.lbl_progress.setMinimumWidth(260)
        # 查询中的"正在搜索"动画:定时器驱动底部文字的转动符 + 动态省略号
        self._progress_base = "就绪"      # 动画以外的正文(进度回调会更新它)
        self._search_title = "小船正在帮你查船期"   # 浮层标题(混查多家时显示并行数)
        self._anim_step = 0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(300)
        self._anim_timer.timeout.connect(self._tick_search_anim)
        bl.addWidget(self.progress, 1)
        bl.addSpacing(12)
        bl.addWidget(self.lbl_progress)
        root.addWidget(bottom)

    def _open_dashboard(self) -> None:
        DashboardDialog(self._history, on_watch_query=self._query_watchlist, parent=self).exec()

    def _query_watchlist(self, ids: list[str]) -> None:
        self.cmb_source.setCurrentIndex(0)
        self.editor.setPlainText("\n".join(ids))
        self._start()

    def _open_schedule_dialog(self) -> None:
        """打开"按船名 + 航次"的船期查询弹窗(独立的查询链路,不影响左侧单号查询)。"""
        from .schedule_dialog import ScheduleDialog
        dlg = ScheduleDialog(self)
        dlg.exec()

    def _soft_shadow(self, widget: QWidget) -> None:
        """给卡片加主题定义的柔和投影(主题未定义投影时为空操作)。

        纯视觉:让白色卡片从背景里"浮"起来,不改变任何布局与交互。
        """
        if not styles.CARD_SHADOW:
            return
        fx = QGraphicsDropShadowEffect(widget)
        fx.setBlurRadius(styles.CARD_SHADOW_BLUR)
        fx.setOffset(0, 5)
        fx.setColor(QColor(styles.CARD_SHADOW))
        widget.setGraphicsEffect(fx)

    def _card_title(self, base: str) -> QLabel:
        """卡片标题:登记下来,换主题时刷新装饰前缀。"""
        lbl = QLabel(f"{styles.DECOR_CARD}{base}")
        lbl.setObjectName("cardTitle")
        self._card_titles.append((lbl, base))
        return lbl

    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        # 数据源卡
        card_src = QFrame()
        card_src.setObjectName("card")
        c1 = QVBoxLayout(card_src)
        c1.setContentsMargins(14, 12, 14, 12)
        c1.setSpacing(8)
        c1.addWidget(self._card_title("① 选择数据源"))
        self.cmb_source = QComboBox()
        self.cmb_source.currentIndexChanged.connect(self._on_source_changed)
        c1.addWidget(self.cmb_source)

        # API Key 输入行(需要凭据的数据源才显示)
        self.w_key_row = QWidget()
        kr = QVBoxLayout(self.w_key_row)
        kr.setContentsMargins(0, 0, 0, 0)
        kr.setSpacing(4)
        self.lbl_key = QLabel("API Key")
        self.lbl_key.setObjectName("hint")
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("粘贴 API Key…")
        # 用 editingFinished(回车/失焦)而不是 textChanged:避免每敲一个字符就写一次注册表
        self.key_edit.editingFinished.connect(self._save_key)
        self.lbl_key_help = QLabel("")
        self.lbl_key_help.setObjectName("hint")
        self.lbl_key_help.setWordWrap(True)
        self.lbl_key_help.setTextInteractionFlags(Qt.TextSelectableByMouse)
        kr.addWidget(self.lbl_key)
        kr.addWidget(self.key_edit)
        kr.addWidget(self.lbl_key_help)
        self.w_key_row.setVisible(False)
        c1.addWidget(self.w_key_row)

        self.lbl_src_desc = QLabel("")
        self.lbl_src_desc.setObjectName("hint")
        self.lbl_src_desc.setWordWrap(True)
        c1.addWidget(self.lbl_src_desc)
        self.btn_open_site = QPushButton("打开官网 ↗")
        self.btn_open_site.setObjectName("ghost")
        self.btn_open_site.clicked.connect(self._open_site)
        c1.addWidget(self.btn_open_site)
        self._soft_shadow(card_src)
        self._cards.append(card_src)
        lay.addWidget(card_src)

        # 单号卡
        card_in = QFrame()
        card_in.setObjectName("card")
        c2 = QVBoxLayout(card_in)
        c2.setContentsMargins(14, 12, 14, 12)
        c2.setSpacing(8)
        c2.addWidget(self._card_title("② 输入查询单号"))
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText(
            "每行一个,支持逗号 / 空格 / 分号分隔\n\n例如:\nSNKO000000000001\nSNKO000000000018"
        )
        self.editor.setMinimumHeight(170)
        c2.addWidget(self.editor)
        btns = QHBoxLayout()
        self.btn_import = QPushButton("📂 导入文件")
        self.btn_import.clicked.connect(self._import_file)
        self.btn_clear = QPushButton("清空")
        self.btn_clear.setObjectName("ghost")
        self.btn_clear.clicked.connect(self.editor.clear)
        btns.addWidget(self.btn_import)
        btns.addWidget(self.btn_clear)
        btns.addStretch(1)
        c2.addLayout(btns)
        if _SHADOW_ON_INPUT_CARD:
            self._soft_shadow(card_in)
        self._cards.append(card_in)
        lay.addWidget(card_in)

        # 操作
        card_run = QFrame()
        card_run.setObjectName("card")
        c3 = QVBoxLayout(card_run)
        c3.setContentsMargins(14, 12, 14, 12)
        c3.setSpacing(8)
        c3.addWidget(self._card_title("③ 开始查询"))
        self.chk_force_refresh = QCheckBox("强制刷新(跳过本地缓存)")
        self.chk_force_refresh.setToolTip("默认短期复用成功结果;勾选后仍访问官网获取最新数据")
        c3.addWidget(self.chk_force_refresh)
        self.btn_start = QPushButton("▶ 开始查询")
        self.btn_start.setObjectName("primary")
        self.btn_start.setMinimumHeight(38)
        self.btn_start.clicked.connect(self._start)
        # 霓虹外发光:Qt 阴影特效做 0 偏移的彩色光晕
        glow = QGraphicsDropShadowEffect(self.btn_start)
        glow.setBlurRadius(26)
        glow.setOffset(0, 0)
        glow.setColor(QColor(styles.ACCENT))
        self.btn_start.setGraphicsEffect(glow)
        c3.addWidget(self.btn_start)
        self.btn_stop = QPushButton("⏹ 停止")
        self.btn_stop.setObjectName("danger")
        self.btn_stop.clicked.connect(self._stop)
        c3.addWidget(self.btn_stop)
        note = QLabel("提示:批量查询会自动限速并重试,失败单号会在表中标红,不会中断整批。")
        note.setObjectName("hint")
        note.setWordWrap(True)
        c3.addWidget(note)
        self._soft_shadow(card_run)
        self._cards.append(card_run)
        lay.addWidget(card_run)
        lay.addStretch(1)
        return panel

    def _build_right_panel(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        bar.addWidget(self._card_title("查询结果"))

        # 状态筛选(按结果表"状态"列过滤显示;新到的行也会套用)
        bar.addSpacing(12)
        self.cmb_filter = QComboBox()
        self.cmb_filter.addItem("全部状态", None)
        for s in TrackStatus:
            self.cmb_filter.addItem(s.value, s.value)
        self.cmb_filter.currentIndexChanged.connect(self._apply_filter)
        self.cmb_filter.setToolTip("按状态筛选结果行")
        bar.addWidget(self.cmb_filter)

        bar.addStretch(1)
        self.btn_retry_failed = QPushButton("🔄 重查失败项")
        self.btn_retry_failed.setObjectName("ghost")
        self.btn_retry_failed.setToolTip("把「查询失败 / 未查到」的单号重新放回输入框并发起查询")
        self.btn_retry_failed.clicked.connect(self._retry_failed)
        self.btn_detail = QPushButton("查看详情")
        self.btn_detail.setObjectName("ghost")
        self.btn_detail.clicked.connect(self._show_detail)
        self.btn_export_excel = QPushButton("💾 导出 Excel")
        self.btn_export_excel.setObjectName("primarySmall")   # 右栏唯一主按钮
        self.btn_export_excel.clicked.connect(lambda: self._export("xlsx"))
        self.btn_export_csv = QPushButton("导出 CSV")
        self.btn_export_csv.setObjectName("ghost")
        self.btn_export_csv.clicked.connect(lambda: self._export("csv"))
        self.btn_export_json = QPushButton("导出 JSON")
        self.btn_export_json.setObjectName("ghost")
        self.btn_export_json.setToolTip("导出完整嵌套结构,便于系统对接")
        self.btn_export_json.clicked.connect(lambda: self._export("json"))
        bar.addWidget(self.btn_retry_failed)
        bar.addWidget(self.btn_detail)
        bar.addWidget(self.btn_export_excel)
        bar.addWidget(self.btn_export_csv)
        bar.addWidget(self.btn_export_json)
        lay.addLayout(bar)

        tools = QHBoxLayout()
        self.inp_result_search = QLineEdit()
        self.inp_result_search.setClearButtonEnabled(True)
        self.inp_result_search.setPlaceholderText("搜索结果:单号、船司、船名航次、港口、箱号或备注;多个关键词用空格分隔")
        self.inp_result_search.setToolTip("在结果表全部列中搜索,并与左侧状态筛选同时生效")
        self.inp_result_search.textChanged.connect(self._apply_filter)
        tools.addWidget(self.inp_result_search, 1)
        self.lbl_result_count = QLabel("共 0 票")
        self.lbl_result_count.setObjectName("hint")
        tools.addWidget(self.lbl_result_count)
        lay.addLayout(tools)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setShowGrid(False)   # 去掉网格线,靠斑马纹与留白分层(更现代)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)   # 长文本出省略号(tooltip 有全文),不再被固定行高从中间裁断
        self.table.setSortingEnabled(True)
        self.table.sortItems(_COL["单号"], Qt.AscendingOrder)
        self.table.cellDoubleClicked.connect(lambda *_: self._show_detail())
        header = self.table.horizontalHeader()
        header.setSectionsMovable(True)
        header.setSortIndicatorShown(True)
        header.setToolTip("点击表头切换升序 / 降序;拖动表头调整列顺序")
        header.sortIndicatorChanged.connect(self._apply_filter)
        for i, w in enumerate(_WIDTHS):
            header.setSectionResizeMode(i, QHeaderView.Interactive)
            self.table.setColumnWidth(i, w)
        for i in _STRETCH_COLS:
            header.setSectionResizeMode(i, QHeaderView.Stretch)
        header.setFixedHeight(38)
        self._result_table_state = TableStateStore(
            self.table, self._settings, "tracking"
        ).attach()

        # 复制:Ctrl+C 复制选中行(TSV,可直接粘进 Excel);右键菜单含更多操作
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_table_menu)
        QShortcut(QKeySequence.Copy, self.table, activated=self._copy_selected)

        # 空态水印(表格无行时显示引导;覆盖在表格上、不拦截鼠标)
        self.empty_hint = QLabel(
            "尚无查询结果\n\n① 左侧粘贴提单号 / 箱号\n② 点击「▶ 开始查询」\n\n结果会实时显示在这里",
            self.table,
        )
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._restyle_empty_hint()

        # 搜索中浮层:查询开始显示在结果区中央,整批查完才淡出(混查多家船司不中断)
        self.search_overlay = QFrame(self.table)
        self.search_overlay.setObjectName("card")
        self.search_overlay.setFixedSize(340, 300)
        self.search_overlay.setAttribute(Qt.WA_TransparentForMouseEvents)  # 不挡表格操作
        ov = QVBoxLayout(self.search_overlay)
        ov.setContentsMargins(20, 14, 20, 16)
        ov.setSpacing(4)
        self.ov_mascot = _TrackingMascotWidget()
        self.ov_text = QLabel("小船正在帮你查船期…")
        self.ov_text.setAlignment(Qt.AlignCenter)
        self.ov_sub = QLabel("")
        self.ov_sub.setAlignment(Qt.AlignCenter)
        self.ov_sub.setWordWrap(True)
        ov.addStretch(1)
        ov.addWidget(self.ov_mascot, 0, Qt.AlignCenter)
        ov.addWidget(self.ov_text)
        ov.addWidget(self.ov_sub)
        ov.addStretch(1)
        self._restyle_search_overlay()
        # 淡出效果(首条结果到达时 1→0 渐隐)
        self._ov_opacity = QGraphicsOpacityEffect(self.search_overlay)
        self.search_overlay.setGraphicsEffect(self._ov_opacity)
        self._ov_fade = QPropertyAnimation(self._ov_opacity, b"opacity", self)
        self._ov_fade.setDuration(450)
        self._ov_fade.setStartValue(1.0)
        self._ov_fade.setEndValue(0.0)
        self._ov_fade.finished.connect(self.search_overlay.hide)
        self.search_overlay.hide()
        lay.addWidget(self.table, 1)
        return panel

    # ---------------------------------------------------------------- 结果表操作
    def _record_for_row(self, row: int) -> TrackRecord | None:
        """从表格行取绑定记录;不能用排序后的行号索引 _records。"""
        if not 0 <= row < self.table.rowCount():
            return None
        item = self.table.item(row, 0)
        rec = item.data(_RECORD_ROLE) if item is not None else None
        return rec if isinstance(rec, TrackRecord) else None

    def _selected_records(self) -> list[TrackRecord]:
        records: list[TrackRecord] = []
        seen: set[int] = set()
        for index in self.table.selectedIndexes():
            rec = self._record_for_row(index.row())
            if rec is not None and id(rec) not in seen:
                seen.add(id(rec))
                records.append(rec)
        return records

    def _copy_rows(self, rows: list[int]) -> None:
        """把指定行复制为 TSV(制表符分隔,可直接粘进 Excel)。"""
        lines = []
        for row in sorted(set(rows)):
            rec = self._record_for_row(row)
            if rec is not None:
                lines.append("\t".join(exp.record_row(rec)))
        if lines:
            QApplication.clipboard().setText("\n".join(lines))
            self.lbl_progress.setText(f"已复制 {len(lines)} 行到剪贴板")

    def _copy_selected(self) -> None:
        self._copy_rows([i.row() for i in self.table.selectedIndexes()])

    def _on_table_menu(self, pos) -> None:
        menu = QMenu(self)
        act_copy = menu.addAction("复制选中行\tCtrl+C")
        act_copy_id = menu.addAction("复制单号")
        act_copy_all = menu.addAction("复制全部")
        menu.addSeparator()
        act_detail = menu.addAction("查看详情")
        act_watch = menu.addAction("加入关注列表")
        act_retry = menu.addAction("🔄 重查失败项")
        has_rows = self.table.rowCount() > 0
        has_sel = bool(self.table.selectedIndexes())
        act_copy.setEnabled(has_sel)
        act_copy_id.setEnabled(has_sel)
        act_copy_all.setEnabled(has_rows)
        act_detail.setEnabled(has_sel)
        act_watch.setEnabled(has_sel)
        act_retry.setEnabled(has_rows)
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is act_copy:
            self._copy_selected()
        elif chosen is act_copy_id:
            ids = [rec.query_id for rec in self._selected_records()]
            if ids:
                QApplication.clipboard().setText("\n".join(dict.fromkeys(ids)))
                self.lbl_progress.setText(f"已复制 {len(set(ids))} 个单号")
        elif chosen is act_copy_all:
            self._copy_rows(list(range(self.table.rowCount())))
        elif chosen is act_detail:
            self._show_detail()
        elif chosen is act_watch:
            self._watch_selected()
        elif chosen is act_retry:
            self._retry_failed()

    def _watch_selected(self) -> None:
        records = self._selected_records()
        for rec in records:
            self._history.add_watch(rec)
        if records:
            self.lbl_progress.setText(f"已关注 {len(records)} 个单号,可在「总览」中查看")

    def _apply_filter(self, *_args) -> None:
        """状态与关键词组合筛选;只隐藏行,不改变记录或导出顺序。"""
        want = self.cmb_filter.currentData()
        terms = self.inp_result_search.text().casefold().split()
        visible = 0
        for row in range(self.table.rowCount()):
            rec = self._record_for_row(row)
            if rec is None:
                self.table.setRowHidden(row, True)
                continue
            row_text = "\t".join(exp.record_row(rec)).casefold()
            matches = (not want or rec.status.value == want) and all(
                term in row_text for term in terms
            )
            self.table.setRowHidden(row, not matches)
            visible += int(matches)
        total = self.table.rowCount()
        self.lbl_result_count.setText(
            f"显示 {visible} / {total} 票" if want or terms else f"共 {total} 票"
        )

    def _retry_failed(self) -> None:
        """把失败/未查到的单号放回输入框并重新发起查询。"""
        ids = [r.query_id for r in self._records
               if r.status in (TrackStatus.ERROR, TrackStatus.NOT_FOUND)]
        if not ids:
            QMessageBox.information(self, "重查", "当前没有失败或未查到的单号。")
            return
        self.editor.setPlainText("\n".join(ids))
        self._start()

    # ---------------------------------------------------------------- 空态水印
    def _restyle_empty_hint(self) -> None:
        self.empty_hint.setStyleSheet(
            f"color: {styles.TEXT_DIM}; background: transparent; font-size: 14px; line-height: 1.8;"
        )

    # ---------------------------------------------------------------- 搜索中浮层
    def _restyle_search_overlay(self) -> None:
        self.ov_text.setStyleSheet(
            f"color: {styles.TEXT}; background: transparent; font-size: 14px; font-weight: 700;"
        )
        self.ov_sub.setStyleSheet(
            f"color: {styles.TEXT_DIM}; background: transparent; font-size: 12px;"
        )

    def _show_search_overlay(self, text: str) -> None:
        """查询开始时在结果区中央显示浮层(若淡出动画在跑,先复位)。"""
        self._ov_fade.stop()
        self._ov_opacity.setOpacity(1.0)
        self.ov_mascot.set_fail(False)
        self.ov_text.setText(self._search_title)
        self.ov_sub.setText(text)
        self.search_overlay.show()
        self.search_overlay.raise_()
        self._center_search_overlay()

    def _fade_search_overlay(self) -> None:
        """首条结果到达后淡出浮层;已在隐藏/淡出中则不动。"""
        if self.search_overlay.isVisible() and self._ov_fade.state() != QPropertyAnimation.Running:
            self._ov_fade.start()

    def _center_search_overlay(self) -> None:
        vp = self.table.viewport()
        w, h = self.search_overlay.width(), self.search_overlay.height()
        self.search_overlay.move(
            vp.x() + max(0, (vp.width() - w) // 2),
            vp.y() + max(0, (vp.height() - h) // 2),
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # 水印跟随表格可视区居中
        vp = self.table.viewport()
        self.empty_hint.setGeometry(vp.geometry())
        self._center_search_overlay()

    # ---------------------------------------------------------------- 行为
    def _fill_adapter_combo(self) -> None:
        self.cmb_source.addItem("🤖 自动识别(按提单号前缀)", "auto")
        for a in ADAPTERS:
            self.cmb_source.addItem(f"{a.display_name}", a.key)
        self._on_source_changed()

    def _adapter(self):
        """返回当前选中的适配器;自动识别模式返回 None。"""
        key = self.cmb_source.currentData()
        if key == "auto" or key is None:
            return None
        return next((a for a in ADAPTERS if a.key == key), ADAPTERS[0])

    def _on_source_changed(self) -> None:
        a = self._adapter()
        if a is None:  # 自动识别模式
            carriers = "\n".join(f"· {ad.display_name}" for ad in ADAPTERS)
            self.lbl_src_desc.setText(
                "自动按提单号前缀识别承运人并分流查询。当前支持:\n" + carriers + "\n"
                "识别不到的会标红提示,请手动选择数据源。"
            )
            self.btn_open_site.setVisible(False)   # 自动模式没有单一官网,禁用不如隐藏
            self.w_key_row.setVisible(False)
            self.key_edit.clear()
            self.editor.setPlaceholderText(
                "可混贴多家船司的单号,每行一个(自动分流查询)\n\n"
                "如: SNKO000000000001\n    EGLV000000000000\n    YMJAN000000000"
            )
            return
        self.lbl_src_desc.setText(a.help_text)
        self.btn_open_site.setVisible(True)
        self.btn_open_site.setEnabled(bool(a.home_url))
        self.editor.setPlaceholderText(
            f"每行一个,支持逗号/空格/分号分隔\n\n格式: {a.id_label}\n示例: {a.example_id}"
        )
        # Key 输入行
        if a.requires_key:
            self.lbl_key.setText(f"{a.key_label}(必填)")
            self.lbl_key_help.setText(a.key_help or "")
            saved = self._settings.value(f"apikey/{a.key}", "")
            if saved:
                self.key_edit.setText(str(saved))
            self.w_key_row.setVisible(True)
        else:
            self.w_key_row.setVisible(False)
            self.key_edit.clear()

    # ---------------------------------------------------------------- 主题切换
    def _switch_theme(self, index: int) -> None:
        key = self.cmb_theme.itemData(index)
        if not key or key == styles.THEME:
            return
        styles.set_theme(str(key))
        self._settings.setValue("ui/theme", styles.THEME)
        self._apply_theme()

    def _apply_theme(self) -> None:
        """把当前主题套到已存在的界面上(不换肤重启,即切即换)。"""
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(styles.QSS)

        # 等宽字体族随主题更新
        self._mono_font.setFamilies(styles.MONO_FAMILIES)

        # 装饰字符(🌸 / 🚢 等)随主题更新
        self.lbl_title.setText(f"{styles.DECOR_TITLE} 船期跟踪台".strip())
        for lbl, base in self._card_titles:
            lbl.setText(f"{styles.DECOR_CARD}{base}")

        # 主按钮霓虹发光颜色
        glow = self.btn_start.graphicsEffect()
        if glow is not None:
            glow.setColor(QColor(styles.ACCENT))

        # 卡片投影颜色(深色系主题 CARD_SHADOW 为空 → 去掉投影)
        for card in self._cards:
            fx = card.graphicsEffect()
            if fx is not None:
                if styles.CARD_SHADOW:
                    fx.setColor(QColor(styles.CARD_SHADOW))
                    fx.setBlurRadius(styles.CARD_SHADOW_BLUR)
                    fx.setEnabled(True)
                else:
                    fx.setEnabled(False)

        # 底部状态文字颜色 + 空态水印颜色
        self.lbl_progress.setStyleSheet(
            f"color: {styles.TEXT_DIM}; background: transparent; font-size: 12px;"
        )
        self._restyle_empty_hint()
        self._restyle_search_overlay()
        sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        for row in range(self.table.rowCount()):
            rec = self._record_for_row(row)
            if rec is not None:
                self._style_row(row, rec)
        self.table.setSortingEnabled(sorting)
        self._apply_filter()

    def _save_key(self, *_args) -> None:
        a = self._adapter()
        if a is not None and a.requires_key:
            self._settings.setValue(f"apikey/{a.key}", self.key_edit.text().strip())

    def _open_site(self) -> None:
        a = self._adapter()
        if a is None or not a.home_url:   # 自动识别模式下无"官网"可开(按钮已禁用,这里兜底)
            return
        QDesktopServices.openUrl(QUrl(a.home_url))

    def _collect_ids(self) -> list[str]:
        return parse_ids(self.editor.toPlainText(), adapter=self._adapter())

    def _import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择单号文件", str(Path.home()),
            "支持文件 (*.xlsx *.csv *.txt);;Excel (*.xlsx);;CSV (*.csv);;文本 (*.txt)",
        )
        if not path:
            return
        try:
            ids = read_ids_file(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(None, "读取失败", f"无法读取文件:\n{e}")
            return
        if not ids:
            QMessageBox.information(self, "导入", "文件中没有识别到单号。")
            return
        cur = self.editor.toPlainText().strip()
        merged = (cur + "\n" if cur else "") + "\n".join(ids)
        self.editor.setPlainText(merged)
        QMessageBox.information(self, "导入成功", f"已从文件导入 {len(ids)} 个单号。")

    # ---------------------------------------------------------------- 查询
    def _start(self) -> None:
        ids = self._collect_ids()
        if not ids:
            QMessageBox.information(self, "提示", "请先输入至少一个单号。")
            return
        if self._worker and self._worker.isRunning():
            return
        if self._worker is not None:
            # 旧 worker 已结束但引用还在(极端情况下未走 _finish_query),覆盖前先释放
            self._worker.deleteLater()
            self._worker = None
        if len(ids) > _BULK_WARN_COUNT:
            ans = QMessageBox.question(
                self, "数量较多",
                f"本次将查询 {len(ids)} 个单号,预计至少需要 {len(ids) * 0.7 / 60:.0f} 分钟。\n\n"
                "确认继续吗?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return

        adapter = self._adapter()
        if adapter is not None and adapter.requires_key:
            key = self.key_edit.text().strip()
            if not key:
                QMessageBox.warning(
                    self, "缺少 API Key",
                    f"数据源“{adapter.display_name}”需要 API Key。\n\n{adapter.key_help or ''}\n\n"
                    "注册并订阅后,把获得的 Key 粘贴到左侧输入框。",
                )
                return
            adapter.api_key = key
            self._settings.setValue(f"apikey/{adapter.key}", key)

        self._records.clear()
        self.table.setRowCount(0)
        self.cmb_filter.setCurrentIndex(0)   # 新批次回到"全部状态"
        self.inp_result_search.clear()
        self._apply_filter()
        self.lbl_summary.setVisible(False)
        self._closing = False          # 新一批查询重置关窗等待状态
        self._closing_since = 0.0
        self.progress.setRange(0, len(ids))
        self.progress.setValue(0)
        # 浮层标题:自动分流且涉及多家船司时,让用户看到"并行"正在发生
        if adapter is None:
            keys = {identify(s) for s in ids}
            n = len({k for k in keys if k and k != DISABLED})
            self._search_title = (f"小船并行查询 {n} 家船司中" if n > 1
                                  else "小船正在帮你查船期")
        else:
            self._search_title = "小船正在帮你查船期"
        self._update_ui_state(True)
        self._progress_base = f"正在搜索 {len(ids)} 个单号"
        self._anim_step = 0
        self._anim_timer.start()          # 开启动效,直到 _finish_query 停止
        self._render_progress()
        self._show_search_overlay(self._progress_base)   # 中央浮层,整批查完才淡出

        if adapter is None:
            runner = RouterRunner(interval=0.7, retries=3)   # 自动分流多数据源
        else:
            runner = QueryRunner(adapter, interval=0.7, retries=3)
        self._worker = QueryWorker(
            runner, ids, parent=self, force_refresh=self.chk_force_refresh.isChecked()
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.record_done.connect(self._on_record)
        self._worker.batch_done.connect(self._on_batch_done)
        self._worker.batch_error.connect(self._on_batch_error)
        self._worker.start()

    def _stop(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.request_stop()
            self._progress_base = "正在停止(等待当前请求返回,可能需要几十秒)"
            self.btn_stop.setEnabled(False)

    _SPINNER = ("◐", "◓", "◑", "◒")   # 转动符,配合省略号营造"正在搜索"的动效

    def _tick_search_anim(self) -> None:
        """查询中每 300ms 刷新一次底部状态文字(转动符 + 动态省略号)。"""
        self._anim_step += 1
        self._render_progress()

    def _render_progress(self) -> None:
        spin = self._SPINNER[self._anim_step % len(self._SPINNER)]
        dots = "." * (self._anim_step % 4)
        self.lbl_progress.setText(f"{spin} {self._progress_base}{dots}")
        if self.search_overlay.isVisible():
            self.ov_mascot.step = self._anim_step   # 驱动小船浮动/摇摆
            self.ov_mascot.update()
            self.ov_text.setText(f"{self._search_title}{dots}")
            self.ov_sub.setText(self._progress_base)

    def _on_progress(self, done: int, total: int, text: str) -> None:
        self.progress.setValue(done)
        self._progress_base = f"{text}   [{done}/{total}]"
        if not self._anim_timer.isActive():
            self.lbl_progress.setText(self._progress_base)

    def _on_record(self, rec: TrackRecord) -> None:
        # 浮层保持显示到整批结束(混查多家船司时不再"查完一家就消失")
        # 用户手动往上翻看结果时不要把他拽回底部(仅在原本就停在底部时才自动跟随)
        sb = self.table.verticalScrollBar()
        stick_to_bottom = sb.value() >= sb.maximum() - 4

        try:
            self._history.add_record(rec)
        except Exception as e:  # noqa: BLE001 - 历史写入失败不影响当前查询
            if not self._history_warned:
                self._history_warned = True
                self.lbl_progress.setText(f"历史记录写入失败:{e}")
        self._records.append(rec)
        sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._style_row(row, rec)
        self.table.setSortingEnabled(sorting)
        # 新增行在恢复排序后重新套用状态与关键词组合筛选。
        self._apply_filter()
        if stick_to_bottom:
            self.table.scrollToBottom()
        self.lbl_summary.setText(f"已完成 {len(self._records)} 票")
        self.lbl_summary.setVisible(True)
        self._update_ui_state(self._worker is not None and self._worker.isRunning())

    def _style_row(self, row: int, rec: TrackRecord) -> None:
        """按当前主题为整行着色/设字体(新增行与换主题时复用)。"""
        values = exp.record_row(rec)
        assert len(values) == len(_COLUMNS), "record_row 与 _COLUMNS 列数不一致(增删列后需同步)"
        status = rec.status.value            # 直接取记录状态,不再依赖列序
        status_color = QColor(styles.STATUS_COLORS.get(status, styles.TEXT))
        for c, v in enumerate(values):
            item = _TrackTableItem(rec, c, v)
            if c == _STATUS_COL:
                item.setText(f"{styles.STATUS_DOTS.get(status, '')} {status}".strip())
                item.setForeground(status_color)
                item.setBackground(QColor(styles.STATUS_BG.get(status, styles.SURFACE)))
                f = item.font()
                f.setBold(True)
                item.setFont(f)
            else:
                item.setForeground(QColor(styles.TEXT))
                item.setBackground(QColor(0, 0, 0, 0))   # 清掉旧主题可能留下的底色
                if c in _MONO_COLS:
                    item.setFont(self._mono_font)
                if c == _ETA_COL and v:
                    # 到港时间跟随状态着色,一眼定位关键信息
                    item.setForeground(status_color)
                    f = item.font()
                    f.setBold(True)
                    item.setFont(f)
            item.setToolTip(v)
            self.table.setItem(row, c, item)

    def _on_batch_done(self, _results: list) -> None:
        self._finish_query()

    def _on_batch_error(self, msg: str) -> None:
        self._finish_query()
        QMessageBox.critical(self, "查询异常", f"批量查询中断:\n{msg}")

    def _finish_query(self) -> None:
        self._anim_timer.stop()           # 停止"正在搜索"动效
        ok = sum(1 for r in self._records
                 if r.status not in (TrackStatus.ERROR, TrackStatus.NOT_FOUND))
        # 整批结束浮层才淡出;全失败时先亮出「查询未完成」彩蛋再退场
        if self._records and ok == 0:
            self.ov_mascot.set_fail(True)
            self.ov_text.setText("唔…一票都没查到")
            self.ov_sub.setText("可以点右上角「🔄 重查失败项」再试一次")
            QTimer.singleShot(1400, self._fade_search_overlay)
        else:
            self._fade_search_overlay()
        self.progress.setValue(self.progress.maximum())
        self.lbl_progress.setText(
            f"完成: 共 {len(self._records)} 票,成功 {ok} 票"
        )
        self.lbl_summary.setText(f"结果 {len(self._records)} 票 · 成功 {ok}")
        self._update_ui_state(False)
        if self._worker:
            self._worker.deleteLater()
            self._worker = None

    def _update_ui_state(self, running: bool) -> None:
        self.btn_start.setEnabled(not running)
        self.btn_start.setText("⏳ 查询中…" if running else "▶ 开始查询")
        # 投影特效不会随 setEnabled 自动失效:禁用时必须同时关掉发光,否则按钮看起来仍可点
        glow = self.btn_start.graphicsEffect()
        if glow is not None:
            glow.setEnabled(not running)
        self.btn_stop.setEnabled(running)
        self.cmb_source.setEnabled(not running)
        self.editor.setEnabled(not running)
        self.btn_import.setEnabled(not running)
        self.btn_clear.setEnabled(not running)
        self.chk_force_refresh.setEnabled(not running)
        self.key_edit.setEnabled(not running)
        has_rows = self.table.rowCount() > 0
        self.btn_detail.setEnabled(has_rows)
        self.btn_export_excel.setEnabled(has_rows)
        self.btn_export_csv.setEnabled(has_rows)
        self.btn_export_json.setEnabled(has_rows)
        self.btn_retry_failed.setEnabled(
            has_rows and any(r.status in (TrackStatus.ERROR, TrackStatus.NOT_FOUND)
                             for r in self._records)
        )
        self.empty_hint.setVisible(not has_rows and not running)   # 搜索中让位给中央浮层

    # ---------------------------------------------------------------- 详情/导出
    def _show_detail(self) -> None:
        rec = self._record_for_row(self.table.currentRow())
        if rec is not None:
            DetailDialog(rec, parent=self).exec()

    def _export(self, kind: str) -> None:
        if not self._records:
            return
        self._output_dir.mkdir(parents=True, exist_ok=True)
        default = self._output_dir / exp.default_filename().name
        if kind == "xlsx":
            pattern = "Excel (*.xlsx)"
        elif kind == "csv":
            default = default.with_suffix(".csv")
            pattern = "CSV (*.csv)"
        else:
            default = default.with_suffix(".json")
            pattern = "JSON (*.json)"
        path, _ = QFileDialog.getSaveFileName(self, "导出结果", str(default), pattern)
        if not path:
            return
        try:
            if kind == "xlsx":
                exp.export_excel(self._records, path)
            elif kind == "csv":
                exp.export_csv(self._records, path)
            else:
                exp.export_json(self._records, path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "导出失败", str(e))
            return
        box = QMessageBox(self)
        box.setWindowTitle("导出成功")
        box.setText(f"已保存到:\n{path}\n\n是否打开所在文件夹?")
        btn_open = box.addButton("打开文件夹", QMessageBox.AcceptRole)
        box.addButton("关闭", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is btn_open:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    # ---------------------------------------------------------------- 收尾
    def closeEvent(self, event) -> None:  # noqa: N802
        """关闭前必须确保后台线程真正停下。

        销毁仍在运行的 QThread 会让 Qt 直接 qFatal 中止进程;而执行器只在"每个单号开始前"
        检查停止标志,单个请求最长可达 request_timeout(默认 30s),所以:
          · 第一次点关闭 → 不阻塞界面(阻塞会让窗口假死),挂到线程 finished 上,请求一返回就自动关;
          · 再次点关闭 → 用户显然不想等,确认后 terminate 兜底(不安全,但优于进程 abort)。
        """
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_stop()
            if not self._closing:
                self._closing = True
                self._closing_since = time.monotonic()
                self._worker.finished.connect(self.close)
                self.lbl_progress.setText("正在停止…(等待当前请求返回后自动关闭)")
                event.ignore()
                return
            # 进入"等待关闭"后 1.5 秒内的重复点击视为误双击,继续等,不弹强制退出框
            if time.monotonic() - self._closing_since < 1.5:
                event.ignore()
                return
            ans = QMessageBox.question(
                self, "查询仍在进行",
                "后台查询还在等待船司响应,强制退出可能丢失该票结果。\n\n仍要退出吗?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                event.ignore()
                return
            worker = self._worker          # 期间线程可能已结束并把 _worker 置空
            if worker is not None and worker.isRunning():
                # Qt 官方明确 terminate() "危险且不保证立即生效"。正常情况下面这行就够了
                # (实测:阻塞在 Python I/O 的线程也能被终止),但万一没停,继续退出就会在销毁
                # 运行中的 QThread 时 abort 进程 —— 用户既然已确认强制退出,就直接结束进程。
                worker.terminate()
                if not worker.wait(2000):
                    os._exit(0)
        self._result_table_state.save()
        self._history.close()
        super().closeEvent(event)
