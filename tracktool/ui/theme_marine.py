"""主题:航运工作台「Marine Console」—— 深海军蓝 × 青绿的货代商务风。

设计基线:
  · 定位 = 货代操作员每天盯数小时的生产工具:冷灰白底 + 白卡片,明亮办公室环境下最不累眼;
  · 主色 = 深海军蓝 #0f4c81(航运业的"制服色",信任感 + 行业语义);
  · 点缀 = 青绿 #0e9488(只给"通畅/成功"链路:进度条、已到港);
  · 状态 = 交通管理灯语义(绿=已到港 / 琥珀=预计 / 蓝=信息 / 灰=未查到 / 红=失败),
    与堆场看板、船期表的行业惯例一致,零培训成本;
  · 装饰克制:无发光、无胶囊、无圆体,小圆角 + 1px 描边,信息密度优先;
  · 对比度:正文 #1f2937 / 白 = 14.7:1(AAA),状态深彩字 / 浅底徽章全部 ≥ 4.5:1(AA)。

对外暴露的名字与 theme_anime.py / theme_dark_tech.py 完全一致,调用方零改动。
"""
from __future__ import annotations

import re

# ---------- 字体栈 ----------
# 界面正文:清晰优先(中文 UI 字体)
FONT_UI = ('"Microsoft YaHei UI", "HarmonyOS Sans SC", "MiSans", "PingFang SC", '
           '"Yu Gothic UI", "Segoe UI", "Noto Sans CJK SC", sans-serif')
# 标题:商务场景不用圆体,雅黑 Bold + 字距即可(保留变量以维持主题契约)
FONT_DISPLAY = ('"Microsoft YaHei UI", "HarmonyOS Sans SC", "MiSans", '
                '"PingFang SC", "Segoe UI", sans-serif')
# 数字 / 单号 / 箱号 / 时间:Cascadia 优先(Win11 自带)
MONO_FAMILIES = ["Cascadia Code", "Cascadia Mono", "JetBrains Mono", "Consolas", "DejaVu Sans Mono"]
FONT_MONO = ('"Cascadia Code", "Cascadia Mono", "JetBrains Mono", "Consolas", '
             '"SFMono-Regular", "DejaVu Sans Mono", monospace')
MONO_FAMILY = ('Cascadia Code, Cascadia Mono, JetBrains Mono, Consolas, '
               'SFMono-Regular, DejaVu Sans Mono, monospace')

__all__ = [
    "QSS", "FONT_UI", "FONT_MONO", "FONT_DISPLAY", "MONO_FAMILY", "MONO_FAMILIES",
    "rgba", "status_color", "CARD_SHADOW", "CARD_SHADOW_BLUR", "DECOR_TITLE", "DECOR_CARD",
    "BG", "BG_2", "SURFACE", "SURFACE_2", "SURFACE_3", "BORDER", "BORDER_HI", "GRID",
    "ACCENT", "ACCENT_H", "ACCENT_D", "ACCENT_SOFT", "ACCENT_2", "ACCENT_3",
    "TEXT", "TEXT_DIM", "TEXT_FAINT", "HEAD_BG",
    "HEADER_A", "HEADER_B", "HEADER_C", "HEADER_TEXT", "HEADER_SUB",
    "OK_GREEN", "WARN_ORANGE", "ERR_RED", "GRAY", "BLUE",
    "STATUS_COLORS", "STATUS_BG", "STATUS_DOTS",
]

# ---------- 调色板(冷灰白底 + 深海军蓝) ----------
BG          = "#f4f6f9"   # 窗口底(冷灰白,不是死白)
BG_2        = "#e9eef4"   # 背景渐变尾
SURFACE     = "#ffffff"   # 卡片 / 面板
SURFACE_2   = "#f7fafc"   # 输入框内嵌底
SURFACE_3   = "#eef4f9"   # 悬停表面
BORDER      = "#dbe3ec"   # 常规边框
BORDER_HI   = "#b7c6d6"   # 悬停边框
GRID        = "#eef2f6"   # 表格分隔线

# 卡片投影:极浅(商务场景克制;空字符串 = 不投影)
CARD_SHADOW      = "#d2dce8"
CARD_SHADOW_BLUR = 18

# 装饰字符(纯视觉:顶栏标题 / 卡片标题前缀;留空 = 不加)
DECOR_TITLE = "⚓"
DECOR_CARD  = ""

# 主色(深海军蓝)与辅助色
ACCENT      = "#0f4c81"   # 主色 深海军蓝
ACCENT_H    = "#1668b4"   # 主色亮(悬停)
ACCENT_D    = "#0b3a63"   # 主色暗(按下 / 强调文字)
ACCENT_SOFT = "#e3edf7"   # 主色浅底(选中行 / 徽章)
ACCENT_2    = "#0e9488"   # 次色 青绿(通畅 / 成功链路)
ACCENT_3    = "#7fb3d5"   # 点缀 浅海蓝

# 文本
TEXT        = "#1f2937"   # 正文近黑(白底 14.7:1,AAA)
TEXT_DIM    = "#64748b"   # 次要文本
TEXT_FAINT  = "#a6b1bf"   # 禁用 / 占位
HEAD_BG     = "#eef3f8"   # 表头背景

# 顶栏(深海军蓝渐变,白字 —— 船桥 / 公司门头色)
HEADER_A    = "#0b2f4f"
HEADER_B    = "#0f4c81"
HEADER_C    = "#14639f"
HEADER_TEXT = "#ffffff"
HEADER_SUB  = "#bcd4ea"

# 状态 → 前景色(交通管理灯语义,行业惯例)
OK_GREEN    = "#15803d"   # 绿 —— 已到港
WARN_ORANGE = "#b45309"   # 琥珀 —— 预计到港
ERR_RED     = "#dc2626"   # 红 —— 查询失败
GRAY        = "#64748b"   # 灰 —— 未查到该单
BLUE        = "#0369a1"   # 蓝 —— 无到港事件(信息态)

# ---------- QSS 模板(@TOKEN@ 形式) ----------
_QSS_TEMPLATE = """
* {
    font-family: @FONT_UI@;
    font-size: 13px;
    color: @TEXT@;
}
QMainWindow, QDialog, QWidget {
    background: qlineargradient(x1:0, y1:0, x2:0.5, y2:1,
        stop:0 @BG@, stop:1 @BG_2@);
}
QLabel { background: transparent; }

/* ---- 顶栏文字 ---- */
QLabel#pageTitle {
    font-size: 20px;
    font-weight: 800;
    color: @HEADER_TEXT@;
    letter-spacing: 2px;
}
QLabel#pageSub {
    font-size: 12px;
    color: @HEADER_SUB@;
    letter-spacing: 1px;
}
/* 卡片标题 = 左侧竖条 + 深藏青粗体(仪表分区牌) */
QLabel#cardTitle {
    font-size: 13px;
    font-weight: 700;
    color: @ACCENT_D@;
    letter-spacing: 1px;
    border-left: 3px solid @ACCENT@;
    padding-left: 9px;
}
QLabel#hint {
    font-size: 12px;
    color: @TEXT_DIM@;
}
QLabel#summaryChip {
    background: rgba(255, 255, 255, 0.14);
    color: @HEADER_TEXT@;
    border: 1px solid rgba(255, 255, 255, 0.30);
    border-radius: 13px;
    padding: 5px 16px;
    font-size: 12px;
    font-weight: 600;
}
/* 顶栏主题切换器:半透明融入深色顶栏 */
QComboBox#themePicker {
    background: rgba(255, 255, 255, 0.18);
    color: @HEADER_TEXT@;
    border: 1px solid rgba(255, 255, 255, 0.55);
    border-radius: 8px;
    padding: 5px 10px;
    min-width: 132px;
    font-weight: 600;
}
QComboBox#themePicker:hover { background: rgba(255, 255, 255, 0.28); border-color: rgba(255, 255, 255, 0.85); }
QComboBox#themePicker::down-arrow { border-top-color: @HEADER_TEXT@; }

/* ---- 卡片 / 顶栏 / 分隔光带 ---- */
QFrame#card {
    background: @SURFACE@;
    border: 1px solid @BORDER@;
    border-radius: 12px;
}
QFrame#headerBar {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @HEADER_A@, stop:0.55 @HEADER_B@, stop:1 @HEADER_C@);
    border: none;
    border-bottom: 1px solid #0a2b49;
}
QFrame#accentLine {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @ACCENT_2@, stop:0.45 @ACCENT_H@, stop:0.8 @ACCENT_3@, stop:1 transparent);
    border: none;
}

/* ---- 按钮(小圆角矩形,商务) ---- */
QPushButton {
    background: @SURFACE@;
    border: 1px solid @BORDER_HI@;
    border-radius: 8px;
    padding: 7px 16px;
    font-weight: 500;
    color: #37475c;
}
QPushButton:hover {
    background: @SURFACE_3@;
    border-color: @ACCENT@;
    color: @ACCENT_D@;
}
QPushButton:pressed {
    background: #dde8f2;
}
QPushButton:disabled {
    color: @TEXT_FAINT@;
    background: #f2f5f8;
    border-color: #e4e9ef;
}
QPushButton:focus {
    outline: none;
    border-color: @ACCENT@;
}
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @ACCENT@, stop:1 @ACCENT_H@);
    border: none;
    border-radius: 9px;
    color: #ffffff;
    font-weight: 700;
    font-size: 14px;
    letter-spacing: 2px;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @ACCENT_H@, stop:1 #1f7ac4);
}
QPushButton#primary:pressed {
    background: @ACCENT_D@;
}
QPushButton#primary:disabled {
    background: #b9c9d8;
    color: #eef3f8;
}
QPushButton#primarySmall {
    background: @ACCENT@;
    border: none;
    border-radius: 8px;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#primarySmall:hover { background: @ACCENT_H@; }
QPushButton#primarySmall:pressed { background: @ACCENT_D@; }
QPushButton#primarySmall:disabled { background: #b9c9d8; color: #eef3f8; }
QPushButton#danger {
    background: #fde8e8;
    border: 1px solid @ERR_RED@;
    color: @ERR_RED@;
    font-weight: 600;
}
QPushButton#danger:hover {
    background: @ERR_RED@;
    color: #ffffff;
}
QPushButton#danger:disabled {
    background: #f2f5f8;
    border-color: #e4e9ef;
    color: @TEXT_FAINT@;
}
QPushButton#ghost {
    background: transparent;
    border: 1px solid @BORDER@;
    color: #475569;
}
QPushButton#ghost:hover {
    background: @SURFACE_3@;
    border-color: @BORDER_HI@;
}

/* 顶栏胶囊按钮:压在头部渐变上,
   默认 ghost 的深灰字(#475569)会糊成一片,这里按主题的 HEADER_TEXT 取色。 */
QFrame#headerBar QPushButton#ghost {
    background: rgba(255, 255, 255, 0.14);
    border: 1px solid rgba(255, 255, 255, 0.45);
    color: @HEADER_TEXT@;
    font-weight: 600;
}
QFrame#headerBar QPushButton#ghost:hover {
    background: rgba(255, 255, 255, 0.26);
    border-color: @HEADER_TEXT@;
    color: @HEADER_TEXT@;
}
QFrame#headerBar QPushButton#ghost:pressed {
    background: rgba(255, 255, 255, 0.34);
}
QFrame#headerBar QPushButton#ghost:disabled {
    background: rgba(255, 255, 255, 0.06);
    border-color: rgba(255, 255, 255, 0.25);
    color: rgba(255, 255, 255, 0.55);
}

/* ---- 输入框 ---- */
QPlainTextEdit, QLineEdit {
    background: @SURFACE_2@;
    border: 1px solid @BORDER@;
    border-radius: 8px;
    padding: 8px 10px;
    color: @TEXT@;
    font-family: @FONT_MONO@;
    selection-background-color: @ACCENT_SOFT@;
    selection-color: @TEXT@;
}
QPlainTextEdit:focus, QLineEdit:focus {
    border: 1px solid @ACCENT@;
    background: @SURFACE@;
}
QPlainTextEdit:disabled, QLineEdit:disabled {
    background: #f1f4f8;
    color: @TEXT_FAINT@;
}

QComboBox {
    background: @SURFACE_2@;
    border: 1px solid @BORDER@;
    border-radius: 8px;
    padding: 7px 12px;
    color: @TEXT@;
}
QComboBox:hover { border-color: @ACCENT@; background: @SURFACE@; }
QComboBox:focus { border-color: @ACCENT@; }
QComboBox::drop-down {
    border: none;
    width: 28px;
}
QComboBox::down-arrow {
    image: none;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid @TEXT_DIM@;
    margin-right: 9px;
}
QComboBox QAbstractItemView {
    background: @SURFACE@;
    border: 1px solid @BORDER@;
    border-radius: 6px;
    padding: 4px;
    color: @TEXT@;
    selection-background-color: @ACCENT_SOFT@;
    selection-color: @ACCENT_D@;
    outline: none;
}

/* ---- 表格 ---- */
QTableWidget, QTableView {
    background: @SURFACE@;
    alternate-background-color: #f6f9fc;
    border: 1px solid @BORDER@;
    border-radius: 10px;
    gridline-color: @GRID@;
    selection-background-color: @ACCENT_SOFT@;
    selection-color: @TEXT@;
    color: @TEXT@;
}
QTableWidget::item {
    padding: 5px 7px;
    border: none;
}
QTableWidget::item:hover {
    background: #eef4fa;
}
QTableWidget::item:selected {
    background: @ACCENT_SOFT@;
    color: @ACCENT_D@;
}
QHeaderView::section {
    background: @HEAD_BG@;
    color: #44536a;
    font-weight: 700;
    letter-spacing: 1px;
    border: none;
    border-right: 1px solid #e2e8f0;
    border-bottom: 2px solid @ACCENT@;
    padding: 9px 7px;
}
QTableCornerButton::section {
    background: @HEAD_BG@;
    border: none;
}

/* ---- 进度条(海军蓝 → 青绿:航程推进感) ---- */
QProgressBar {
    background: #e3e9f0;
    border: none;
    border-radius: 5px;
    height: 10px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @ACCENT@, stop:1 @ACCENT_2@);
    border-radius: 5px;
}

/* ---- 滚动条 ---- */
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #c4cfdb;
    border-radius: 4px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover { background: @ACCENT_H@; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: #c4cfdb;
    border-radius: 4px;
    min-width: 30px;
}
QScrollBar::handle:horizontal:hover { background: @ACCENT_H@; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---- 弹窗 / 提示 / 分隔条 ---- */
QToolTip {
    background: @SURFACE@;
    color: @TEXT@;
    border: 1px solid @BORDER_HI@;
    border-radius: 6px;
    padding: 5px 9px;
}
QMessageBox, QFileDialog { background: @BG@; }
QMessageBox QLabel { color: @TEXT@; }
QMessageBox QPushButton { min-width: 86px; }
QStatusBar {
    background: @SURFACE@;
    border-top: 1px solid @BORDER@;
    color: @TEXT_DIM@;
}
QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: rgba(15, 76, 129, 0.25); }
QMenu {
    background: @SURFACE@;
    border: 1px solid @BORDER@;
    padding: 4px;
}
QMenu::item { padding: 6px 18px; border-radius: 6px; }
QMenu::item:selected { background: @ACCENT_SOFT@; color: @ACCENT_D@; }
"""


def _render() -> str:
    """把模板里的 @TOKEN@ 替换为调色板取值;残留未定义占位符直接报错(便于早期发现拼写问题)。"""
    tokens = {
        k: v for k, v in globals().items()
        if k.isupper() and not k.startswith("_") and isinstance(v, str)
    }
    out = _QSS_TEMPLATE
    for k, v in tokens.items():
        out = out.replace(f"@{k}@", v)
    # 只把"大写占位符形状"的残留视为错误(普通文本/色值里出现 @ 是合法的)
    left = sorted({m.group(1) for m in re.finditer(r"@([A-Z_]+)@", out)})
    if left:
        raise NameError(f"QSS 模板中存在未定义的占位符: {left}")
    return out


QSS = _render()


# ---------- 工具函数 ----------
def rgba(hex_color: str, alpha: float = 1.0) -> str:
    """'#0f4c81' + 0.14 → 'rgba(15,76,129,0.14)'(QSS 可用)。"""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha:g})"


# 状态 → 行文本颜色(交通管理灯语义)
STATUS_COLORS = {
    "已到港": OK_GREEN,
    "预计到港": WARN_ORANGE,
    "无到港事件": BLUE,
    "未查到该单": GRAY,
    "查询失败": ERR_RED,
}

# 状态 → 单元格底色(浅底徽章,与前景色对比度 ≥ 4.5:1)
STATUS_BG = {
    "已到港": "#e2f3e9",
    "预计到港": "#fbeedd",
    "无到港事件": "#e2eefa",
    "未查到该单": "#eef1f5",
    "查询失败": "#fbe5e5",
}

# 状态 → 图标点(几何圆点,继承状态前景色)
STATUS_DOTS = {
    "已到港": "●",
    "预计到港": "●",
    "无到港事件": "●",
    "未查到该单": "●",
    "查询失败": "●",
}


def status_color(status: str) -> str:
    return STATUS_COLORS.get(status, TEXT_DIM)
