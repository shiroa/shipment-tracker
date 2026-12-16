"""单票详情弹窗:完整事件时间线与集装箱信息。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..models import TrackRecord, TrackStatus
from . import styles


def _mono_font() -> QFont:
    f = QFont()
    f.setFamilies(styles.MONO_FAMILIES)
    f.setStyleHint(QFont.Monospace)
    f.setPixelSize(13)
    return f


def _kv_label(value: str, color: str | None = None, mono: bool = False) -> QLabel:
    lab = QLabel(value or "—")
    if color:
        css = f"color: {color}; font-weight: 600; font-size: 14px;"
    else:
        css = "font-size: 13px;"
    if mono:
        css += f"font-family: {styles.MONO_FAMILY}; letter-spacing: 0.5px;"
    lab.setStyleSheet(css)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lab


class DetailDialog(QDialog):
    def __init__(self, rec: TrackRecord, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"详情 — {rec.query_id}")
        self.resize(760, 560)
        self.setMinimumSize(640, 420)
        self._mono = _mono_font()
        self.setStyleSheet(styles.QSS)   # 自身也套用主题,独立打开(或预览)时视觉一致

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        # 标题行(状态徽章,带同色霓虹发光)
        status = rec.status.value
        color = styles.STATUS_COLORS.get(status, styles.TEXT_DIM)
        title = QLabel(f"{styles.STATUS_DOTS.get(status, '')} 查询结果 · {status}")
        title.setStyleSheet(
            f"font-size: 15px; font-weight: 700; color: {color};"
            f"background: {styles.rgba(color, 0.14)};"
            f"border: 1px solid {styles.rgba(color, 0.50)};"
            "border-radius: 10px; padding: 8px 14px; letter-spacing: 1px;"
        )
        glow = QGraphicsDropShadowEffect(title)
        glow.setBlurRadius(24)
        glow.setOffset(0, 0)
        glow.setColor(QColor(color))
        title.setGraphicsEffect(glow)
        root.addWidget(title)

        # 概要卡片
        card = QFrame()
        card.setObjectName("card")
        grid = QGridLayout(card)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(8)
        rows = [
            ("单号", rec.query_id, None, True),
            ("船名 / 航次", rec.vessel_voyage, None, False),
            ("航线服务", rec.service, None, False),
            ("收货地", rec.receipt, None, False),
            ("装港", rec.pol, None, False),
            ("开船(ETD)", rec.etd, None, True),
            ("卸港 / 到港码头", rec.pod, None, False),
            ("到港时间(ETA)", rec.eta, color, True),
            ("最终交付地", rec.delivery, None, False),
            ("官网更新时间", rec.source_updated_at, None, True),
            ("最新动态", " · ".join(x for x in (rec.latest_event_time, rec.latest_status,
                                              rec.latest_location) if x), None, False),
            ("备注", rec.message, _err_color() if rec.status == TrackStatus.ERROR else None, False),
        ]
        for i, (k, v, c, mono) in enumerate(rows):
            key = QLabel(k)
            key.setStyleSheet(f"color: {styles.TEXT_DIM}; font-size: 12px; letter-spacing: 1px;")
            grid.addWidget(key, i // 2, (i % 2) * 2)
            grid.addWidget(_kv_label(v, c, mono), i // 2, (i % 2) * 2 + 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        if styles.CARD_SHADOW:   # 主题定义的柔和投影(深色主题为空,自动跳过)
            card_fx = QGraphicsDropShadowEffect(card)
            card_fx.setBlurRadius(styles.CARD_SHADOW_BLUR)
            card_fx.setOffset(0, 5)
            card_fx.setColor(QColor(styles.CARD_SHADOW))
            card.setGraphicsEffect(card_fx)
        root.addWidget(card)

        # 官方核查链接:点击直接用浏览器打开对应官网页面人工核对
        if rec.detail_url:
            link_card = QFrame()
            link_card.setObjectName("card")
            lr = QHBoxLayout(link_card)
            lr.setContentsMargins(14, 10, 14, 10)
            lab = QLabel("🔗 核查链接")
            lab.setStyleSheet(f"color: {styles.TEXT_DIM}; font-size: 12px; letter-spacing: 1px; background: transparent;")
            link = QLabel(f'<a href="{rec.detail_url}">{rec.detail_url}</a>')
            link.setOpenExternalLinks(True)   # 点击走系统默认浏览器
            link.setTextInteractionFlags(Qt.TextSelectableByMouse)
            link.setStyleSheet(
                f"font-size: 12px; background: transparent; font-family: {styles.MONO_FAMILY};"
            )
            link.setToolTip("点击在浏览器中打开官网核查")
            copy_btn = QPushButton("📋 复制链接")
            copy_btn.setObjectName("ghost")
            copy_btn.setToolTip("复制核查链接,可直接粘贴到微信 / 邮件发给客户")
            def _copy_link(_checked=False, btn=copy_btn, url=rec.detail_url):
                QGuiApplication.clipboard().setText(url)
                btn.setText("已复制 ✓")
                QTimer.singleShot(1500, lambda: btn.setText("📋 复制链接"))
            copy_btn.clicked.connect(_copy_link)
            lr.addWidget(lab)
            lr.addWidget(link, 1)
            lr.addWidget(copy_btn)
            root.addWidget(link_card)

        if rec.legs:
            leg_title = QLabel(f"{styles.DECOR_CARD}分段航程 · 中转 {rec.transshipment_count} 次")
            leg_title.setObjectName("cardTitle")
            root.addWidget(leg_title)
            leg_table = QTableWidget(0, 8)
            leg_table.setHorizontalHeaderLabels(
                ["程", "船名 / 航次", "起点", "讫点", "ETD", "ETA", "实际开船", "实际到港"]
            )
            leg_table.verticalHeader().setVisible(False)
            leg_table.setEditTriggers(QTableWidget.NoEditTriggers)
            leg_table.setSelectionBehavior(QTableWidget.SelectRows)
            leg_table.setFixedHeight(min(170, 40 + len(rec.legs) * 32))
            for i in range(7):
                leg_table.horizontalHeader().setSectionResizeMode(i, QHeaderView.ResizeToContents)
            leg_table.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)
            for leg in rec.legs:
                origin = " / ".join(x for x in (leg.origin, leg.origin_code, leg.origin_terminal) if x)
                destination = " / ".join(
                    x for x in (leg.destination, leg.destination_code, leg.destination_terminal) if x
                )
                row = leg_table.rowCount()
                leg_table.insertRow(row)
                for col, text in enumerate((str(leg.seq), leg.vessel_voyage, origin, destination,
                                            leg.etd, leg.eta, leg.actual_departure, leg.actual_arrival)):
                    leg_table.setItem(row, col, QTableWidgetItem(text or "—"))
            root.addWidget(leg_table)

        # 事件时间线表
        ev_title = QLabel(f"{styles.DECOR_CARD}事件时间线")
        ev_title.setObjectName("cardTitle")
        root.addWidget(ev_title)
        ev_table = QTableWidget(0, 4)
        ev_table.setHorizontalHeaderLabels(["时间", "事件", "对象 / 单号", "地点"])
        ev_table.verticalHeader().setVisible(False)
        ev_table.verticalHeader().setDefaultSectionSize(30)
        ev_table.setShowGrid(False)
        ev_table.setEditTriggers(QTableWidget.NoEditTriggers)
        ev_table.setSelectionBehavior(QTableWidget.SelectRows)
        ev_table.setAlternatingRowColors(True)
        header = ev_table.horizontalHeader()
        header.setFixedHeight(36)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        for ev in rec.events:
            r = ev_table.rowCount()
            ev_table.insertRow(r)
            cells = [
                ev.datetime or "—",
                ev.label,
                ev.reference or "—",
                ev.location or "—",
            ]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == 0:
                    item.setFont(self._mono)
                ev_table.setItem(r, c, item)
        root.addWidget(ev_table, 1)

        # 集装箱
        if rec.containers:
            cnt_label = QLabel(
                "集装箱:  " + "　|　".join(
                    "  ".join(x for x in (c.number, c.type_size, c.full_empty, c.note) if x)
                    for c in rec.containers
                )
            )
            cnt_label.setStyleSheet(
                f"color: {styles.TEXT_DIM}; font-size: 12px; background: transparent;"
                f"font-family: {styles.MONO_FAMILY}; letter-spacing: 0.5px;"
            )
            cnt_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            root.addWidget(cnt_label)

        # 底部按钮
        btns = QHBoxLayout()
        btns.addStretch(1)

        close_btn = QPushButton("关闭")
        close_btn.setObjectName("ghost")
        close_btn.clicked.connect(self.accept)
        btns.addWidget(close_btn)
        root.addLayout(btns)


def _err_color() -> str:
    """失败状态的强调色(运行时取,换主题后自动跟随;新主题缺该键时降级)。"""
    return styles.STATUS_COLORS.get("查询失败", styles.TEXT_DIM)
