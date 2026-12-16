"""主题:航海「指挥中心」深色科技风(深空蓝 + 青蓝霓虹 + 玻璃拟态)。

这是第一版深色改版的调色板,现作为可选主题保留。
切换方式见 `styles.py`(改 THEME 常量,或设环境变量 TRACKTOOL_THEME=dark_tech)。

对外暴露的名字与其它主题完全一致(QSS / 调色板常量 / MONO_FAMILIES / STATUS_* / rgba),
因此 main_window.py 与 detail_dialog.py 无需任何改动即可在主题之间切换。
"""
from __future__ import annotations

import re

# ---------- 字体栈 ----------
# 界面字体:优先系统最清晰的中文 UI 字体
FONT_UI = ('"Microsoft YaHei UI", "HarmonyOS Sans SC", "MiSans", "PingFang SC", '
           '"Segoe UI Variable Text", "Segoe UI", "Noto Sans CJK SC", sans-serif')
# 标题/装饰字体:科技风不额外区分,沿用界面字体
FONT_DISPLAY = FONT_UI
# 等宽字体:用于单号 / 箱号 / 时间 / 数字列(科技感的关键)
MONO_FAMILIES = ["JetBrains Mono", "Cascadia Mono", "Cascadia Code", "Consolas", "DejaVu Sans Mono"]
FONT_MONO = ('"JetBrains Mono", "Cascadia Mono", "Cascadia Code", "Consolas", '
             '"SFMono-Regular", "DejaVu Sans Mono", monospace')
MONO_FAMILY = ('JetBrains Mono, Cascadia Mono, Consolas, SFMono-Regular, '
               'DejaVu Sans Mono, monospace')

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

# ---------- 调色板(深色科技风) ----------
# 底层 / 表面
BG          = "#070c16"   # 窗口底色(深空)
BG_2        = "#0a1120"   # 背景渐变尾色
SURFACE     = "#0f1728"   # 卡片 / 面板(玻璃)
SURFACE_2   = "#0a1220"   # 输入框内嵌底
SURFACE_3   = "#152441"   # 悬停表面
BORDER      = "#1e2c48"   # 常规边框(冷蓝灰)
BORDER_HI   = "#2f4a74"   # 悬停边框
GRID        = "#16223a"   # 表格网格线

# 卡片投影:深色主题保持无投影(空字符串 = 不投影)
CARD_SHADOW      = ""
CARD_SHADOW_BLUR = 0

# 装饰字符:保持第一版深色改版的原始文案
DECOR_TITLE = "🚢"
DECOR_CARD  = ""

# 主色(霓虹青)与辅助色
ACCENT      = "#22d3ee"   # 主色 cyan-400
ACCENT_H    = "#67e8f9"   # 主色亮(悬停/发光)
ACCENT_D    = "#0891b2"   # 主色暗(按下)
ACCENT_SOFT = "#123043"   # 主色浅底(选中行)
ACCENT_2    = "#3b82f6"   # 次色 blue-500
ACCENT_3    = "#a855f7"   # 点缀 violet-500(渐变收尾)

# 文本
TEXT        = "#e8f1ff"   # 主文本
TEXT_DIM    = "#8ea6c8"   # 次要文本
TEXT_FAINT  = "#5d7396"   # 弱化文本(禁用/占位)
HEAD_BG     = "#0c1526"   # 表头背景

# 顶栏(深空 → 深海军蓝渐变)
HEADER_A    = "#06101f"
HEADER_B    = "#0b2540"
HEADER_C    = "#0d3350"
HEADER_TEXT = "#f2f9ff"
HEADER_SUB  = "#7fa8c9"

# 状态 → 前景色(深底可读的霓虹亮色调)
OK_GREEN    = "#34d399"   # emerald-400
WARN_ORANGE = "#fbbf24"   # amber-400
ERR_RED     = "#fb7185"   # rose-400
GRAY        = "#94a3b8"   # slate-400
BLUE        = "#60a5fa"   # blue-400

# ---------- QSS 模板(@TOKEN@ 形式,免去 f-string 大括号转义) ----------
_QSS_TEMPLATE = """
* {
    font-family: @FONT_UI@;
    font-size: 13px;
    color: @TEXT@;
}
QMainWindow, QDialog, QWidget {
    background: qlineargradient(x1:0, y1:0, x2:0.7, y2:1,
        stop:0 @BG@, stop:0.45 @BG_2@, stop:1 @BG@);
}
QLabel { background: transparent; }

/* ---- 顶栏文字 ---- */
QLabel#pageTitle {
    font-size: 21px;
    font-weight: 800;
    color: @HEADER_TEXT@;
    letter-spacing: 3px;
}
QLabel#pageSub {
    font-size: 12px;
    color: @HEADER_SUB@;
    letter-spacing: 1px;
}
QLabel#cardTitle {
    font-size: 13px;
    font-weight: 700;
    color: #d6e9ff;
    letter-spacing: 1px;
    border-left: 3px solid @ACCENT@;
    padding-left: 9px;
}
QLabel#hint {
    font-size: 12px;
    color: @TEXT_DIM@;
}
QLabel#summaryChip {
    background: rgba(34, 211, 238, 0.10);
    color: #a5f3fc;
    border: 1px solid rgba(34, 211, 238, 0.38);
    border-radius: 13px;
    padding: 5px 16px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
}
/* 顶栏主题切换器:半透明融入深色顶栏 */
QComboBox#themePicker {
    background: rgba(34, 211, 238, 0.14);
    color: @HEADER_TEXT@;
    border: 1px solid rgba(34, 211, 238, 0.55);
    border-radius: 8px;
    padding: 5px 10px;
    min-width: 132px;
    font-weight: 600;
}
QComboBox#themePicker:hover { background: rgba(34, 211, 238, 0.24); border-color: rgba(34, 211, 238, 0.85); }
QComboBox#themePicker::down-arrow { border-top-color: #a5f3fc; }

/* ---- 卡片 / 顶栏 / 光带 ---- */
QFrame#card {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #121d33, stop:1 #0c1524);
    border: 1px solid @BORDER@;
    border-radius: 14px;
}
QFrame#headerBar {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 @HEADER_A@, stop:0.55 @HEADER_B@, stop:1 @HEADER_C@);
    border: none;
    border-bottom: 1px solid #14324f;
}
QFrame#accentLine {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @ACCENT@, stop:0.45 @ACCENT_2@, stop:0.8 @ACCENT_3@, stop:1 transparent);
    border: none;
}

/* ---- 按钮 ---- */
QPushButton {
    background: #101b2d;
    border: 1px solid #22314e;
    border-radius: 9px;
    padding: 7px 16px;
    font-weight: 600;
    color: #b9cde8;
}
QPushButton:hover {
    background: @SURFACE_3@;
    border-color: @ACCENT@;
    color: #7dd3fc;
}
QPushButton:pressed {
    background: #182c4d;
}
QPushButton:disabled {
    color: #4a5c78;
    background: #0d1523;
    border-color: #1a2540;
}
QPushButton:focus {
    outline: none;
    border-color: @ACCENT@;
}
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @ACCENT_D@, stop:0.5 #06b6d4, stop:1 @ACCENT_2@);
    border: 1px solid @ACCENT_H@;
    border-radius: 10px;
    color: #04141d;
    font-weight: 800;
    font-size: 14px;
    letter-spacing: 2px;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @ACCENT@, stop:0.5 #38bdf8, stop:1 #60a5fa);
    border-color: #a5f3fc;
}
QPushButton#primary:pressed {
    background: @ACCENT_D@;
    color: #04141d;
}
QPushButton#primary:disabled {
    background: #17263d;
    border-color: #1f3253;
    color: #54708f;
}
QPushButton#primarySmall {
    background: @ACCENT_D@;
    border: 1px solid @ACCENT@;
    border-radius: 9px;
    color: #ecfeff;
    font-weight: 700;
}
QPushButton#primarySmall:hover { background: @ACCENT@; color: #04141d; }
QPushButton#primarySmall:pressed { background: @ACCENT_D@; }
QPushButton#primarySmall:disabled { background: #17263d; border-color: #1f3253; color: #54708f; }
QPushButton#danger {
    background: #33192b;
    border: 1px solid @ERR_RED@;
    color: #fda4af;
    font-weight: 600;
}
QPushButton#danger:hover {
    background: @ERR_RED@;
    color: #ffffff;
}
QPushButton#danger:disabled {
    background: #0d1523;
    border-color: #1a2540;
    color: #4a5c78;
}
QPushButton#ghost {
    background: transparent;
    border: 1px solid #24334f;
    color: #9fb8dc;
}
QPushButton#ghost:hover {
    background: #131f36;
    border-color: @ACCENT@;
    color: #7dd3fc;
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
    border-radius: 9px;
    padding: 8px 10px;
    color: #dcebff;
    font-family: @FONT_MONO@;
    selection-background-color: #155e75;
    selection-color: #e0f7ff;
}
QPlainTextEdit:focus, QLineEdit:focus {
    border: 1px solid @ACCENT@;
    background: #0c1626;
}
QPlainTextEdit:disabled, QLineEdit:disabled {
    background: #0b1220;
    color: @TEXT_FAINT@;
    border-color: #182339;
}

QComboBox {
    background: @SURFACE_2@;
    border: 1px solid @BORDER@;
    border-radius: 9px;
    padding: 7px 12px;
    color: @TEXT@;
}
QComboBox:hover { border-color: @ACCENT@; background: #0c1626; }
QComboBox:focus { border-color: @ACCENT@; }
QComboBox::drop-down {
    border: none;
    width: 28px;
}
QComboBox::down-arrow {
    image: none;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid @ACCENT@;
    margin-right: 9px;
}
QComboBox QAbstractItemView {
    background: #0e1828;
    border: 1px solid #24334f;
    border-radius: 6px;
    padding: 4px;
    color: #dbe9ff;
    selection-background-color: @ACCENT_SOFT@;
    selection-color: #a5f3fc;
    outline: none;
}

/* ---- 表格 ---- */
QTableWidget, QTableView {
    background: #0b1322;
    alternate-background-color: #0e182a;
    border: 1px solid @BORDER@;
    border-radius: 12px;
    gridline-color: @GRID@;
    selection-background-color: #14405e;
    selection-color: #ffffff;
    color: #dbe9ff;
}
QTableWidget::item {
    padding: 5px 8px;
    border: none;
}
QTableWidget::item:hover {
    background: #14243d;
}
QTableWidget::item:selected {
    background: #14405e;
    color: #ffffff;
}
QHeaderView::section {
    background: @HEAD_BG@;
    color: #9db8dc;
    font-weight: 700;
    letter-spacing: 1px;
    border: none;
    border-right: 1px solid @GRID@;
    border-bottom: 1px solid @ACCENT@;
    padding: 9px 8px;
}
QHeaderView::section:hover {
    color: @ACCENT_H@;
}
QTableCornerButton::section {
    background: @HEAD_BG@;
    border: none;
}

/* ---- 进度条 ---- */
QProgressBar {
    background: #101a2c;
    border: 1px solid #1a2740;
    border-radius: 5px;
    height: 10px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @ACCENT@, stop:0.6 #38bdf8, stop:1 @ACCENT_2@);
    border-radius: 4px;
}

/* ---- 滚动条 ---- */
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #24344f;
    border-radius: 4px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover { background: @ACCENT_2@; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: #24344f;
    border-radius: 4px;
    min-width: 30px;
}
QScrollBar::handle:horizontal:hover { background: @ACCENT_2@; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---- 弹窗 / 提示 / 分隔条 ---- */
QToolTip {
    background: @SURFACE@;
    color: #dbe9ff;
    border: 1px solid @ACCENT@;
    border-radius: 6px;
    padding: 5px 9px;
}
QMessageBox, QFileDialog { background: @SURFACE@; }
QMessageBox QLabel { color: @TEXT@; }
QMessageBox QPushButton { min-width: 86px; }
QStatusBar {
    background: @SURFACE@;
    border-top: 1px solid @BORDER@;
    color: @TEXT_DIM@;
}
QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: rgba(34, 211, 238, 0.35); }
QMenu {
    background: #0e1828;
    border: 1px solid #24334f;
    padding: 4px;
}
QMenu::item { padding: 6px 18px; border-radius: 5px; }
QMenu::item:selected { background: @ACCENT_SOFT@; color: #a5f3fc; }
"""


def _render() -> str:
    """把模板里的 @TOKEN@ 替换为调色板取值;若残留未定义占位符则直接报错(便于早期发现拼写问题)。"""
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
    """'#22d3ee' + 0.18 → 'rgba(34,211,238,0.18)'(QSS 可用)。"""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha:g})"


# 状态 → 行文本颜色(深底可读的霓虹亮色调)
STATUS_COLORS = {
    "已到港": OK_GREEN,
    "预计到港": WARN_ORANGE,
    "无到港事件": BLUE,
    "未查到该单": GRAY,
    "查询失败": ERR_RED,
}

# 状态 → 单元格底色(#AARRGGBB,半透明色块叠在深色表底上 = 玻璃徽章感)
STATUS_BG = {
    "已到港": "#2634d399",
    "预计到港": "#26fbbf24",
    "无到港事件": "#2660a5fa",
    "未查到该单": "#1f94a3b8",
    "查询失败": "#26fb7185",
}

# 状态 → 图标点(几何圆点:跟随状态前景色,比彩色 emoji 更贴合霓虹配色、更纤薄)
STATUS_DOTS = {
    "已到港": "●",
    "预计到港": "●",
    "无到港事件": "●",
    "未查到该单": "●",
    "查询失败": "●",
}


def status_color(status: str) -> str:
    return STATUS_COLORS.get(status, TEXT_DIM)
