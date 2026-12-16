"""主题:二次元「马卡龙 × 日系 Galgame 系统界面」——樱粉 / 薰衣草 / 天空蓝 三段粉彩。

设计基线:
  · 底色 = 樱雪白(#fff6fb)→ 淡薰衣草(#f4f1ff)极浅渐变,长时间看表格不累眼;
  · 主色 = 樱粉 #ff7fb0,辅色 = 紫罗兰 #a78bfa 与天空蓝 #7dd3fc(粉→紫→蓝 是 ACG 最经典的糖果渐变);
  · 卡片 = 白色「贴纸」:大圆角 + 粉色描边 + 顶部 3px 樱粉压条;
  · 标题 = 糖果胶囊标签(粉底 / 玫红字),标题字用圆体(幼圆 / Yu Gothic UI);
  · 状态 = 粉彩徽章(薄荷绿 / 杏橙 / 天蓝 / 灰 / 玫红),浅底深字,WAI 对比度全部 ≥ AA;
  · 交互件 = 胶囊按钮 + 粉色外发光(QGraphicsDropShadowEffect,颜色取自 ACCENT,自动跟随主题)。

零图片依赖:全部装饰由 QSS(border-radius / qlineargradient / border)+ 圆体字完成,
不需要任何贴图素材,也就没有资源路径与打包问题。

对外暴露的名字与 theme_dark_tech.py 完全一致,调用方(main_window / detail_dialog)零改动。
"""
from __future__ import annotations

import re

# ---------- 字体栈 ----------
# 界面正文:清晰优先(中文 UI 字体)
FONT_UI = ('"Microsoft YaHei UI", "HarmonyOS Sans SC", "MiSans", "PingFang SC", '
           '"Yu Gothic UI", "Segoe UI", "Noto Sans CJK SC", sans-serif')
# 标题 / 装饰:圆体优先 —— 幼圆(Windows 中文版自带)是最容易拿到的二次元圆体;
# 没有幼圆则退到日文 Yu Gothic UI,再退到雅黑。想要更浓的 ACG 味可自行安装
# 「阿里巴巴普惠体」「Chill Round」「优设标题黑」并把它加到最前面。
FONT_DISPLAY = ('"YouYuan", "幼圆", "Yu Gothic UI", "Meiryo UI", '
                '"Microsoft YaHei UI", "Segoe UI", sans-serif')
# 数字 / 单号 / 箱号 / 时间:Cascadia 系列带圆角终端感,比 JetBrains 更"软"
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

# ---------- 调色板(马卡龙 / 粉彩) ----------
# 底层 / 表面
BG          = "#ffeaf5"   # 窗口底色(樱雪粉)
BG_2        = "#ece6ff"   # 背景渐变尾(淡薰衣草)
SURFACE     = "#ffffff"   # 卡片 / 面板(纯白贴纸)
SURFACE_2   = "#fffafd"   # 输入框内嵌底(带一丝粉)
SURFACE_3   = "#fff1f8"   # 悬停表面
BORDER      = "#f4cfe6"   # 常规边框(樱花粉)
BORDER_HI   = "#ffb3d9"   # 悬停边框
GRID        = "#f9ecf5"   # 表格分隔线

# 卡片投影:让白色「贴纸」浮在粉底之上(0/空字符串 = 不投影)
CARD_SHADOW      = "#f2a8ce"
CARD_SHADOW_BLUR = 30

# 装饰字符(纯视觉:顶栏标题 / 卡片标题前缀;留空 = 不加)
DECOR_TITLE = "🌸"
DECOR_CARD  = "✿ "

# 主色(樱粉)与辅助色
ACCENT      = "#ff7fb0"   # 主色 樱粉
ACCENT_H    = "#ffa6c9"   # 主色亮(悬停 / 发光)
ACCENT_D    = "#b8306a"   # 主色暗(按下 / 强调文字;深玫红保证 AA 对比度)
ACCENT_SOFT = "#ffe4f0"   # 主色浅底(选中行 / 胶囊标签 / 斑马强调)
ACCENT_2    = "#a78bfa"   # 次色 紫罗兰
ACCENT_3    = "#7dd3fc"   # 点缀 天空蓝

# 文本(深紫灰,比纯黑柔和,长时间阅读更像"纸质台本")
TEXT        = "#4b3f63"
TEXT_DIM    = "#7a6b96"
TEXT_FAINT  = "#c0b3d4"
HEAD_BG     = "#ffeef7"   # 表头背景(QSS 里实际用渐变)

# 顶栏(樱空渐变:樱粉 → 薰衣草 → 天空蓝)
HEADER_A    = "#ffc2e0"
HEADER_B    = "#dcc8ff"
HEADER_C    = "#c2e4ff"
HEADER_TEXT = "#5c2a5e"   # 深梅紫标题
HEADER_SUB  = "#63456f"

# 状态 → 前景色(浅底可读的深彩调;色值经 WCAG 实算,与各自徽章底 ≥ 4.5:1)
OK_GREEN    = "#0f7a5c"   # 深薄荷 —— 已到港
WARN_ORANGE = "#96610f"   # 焦糖金 —— 预计到港
ERR_RED     = "#c02a5e"   # 深玫红 —— 查询失败
GRAY        = "#5f6b80"   # 石板灰 —— 未查到该单
BLUE        = "#1c66b5"   # 深海蓝 —— 无到港事件

# ---------- QSS 模板(@TOKEN@ 形式) ----------
_QSS_TEMPLATE = """
* {
    font-family: @FONT_UI@;
    font-size: 13px;
    color: @TEXT@;
}
QMainWindow, QDialog, QWidget {
    background: qlineargradient(x1:0, y1:0, x2:0.7, y2:1,
        stop:0 @BG@, stop:0.5 @BG_2@, stop:1 @BG@);
}
QLabel { background: transparent; }

/* ---- 顶栏文字(圆体,海报感) ---- */
QLabel#pageTitle {
    font-family: @FONT_DISPLAY@;
    font-size: 24px;
    font-weight: 800;
    color: @HEADER_TEXT@;
    letter-spacing: 5px;
}
QLabel#pageSub {
    font-size: 12px;
    color: @HEADER_SUB@;
    letter-spacing: 2px;
}
/* 卡片标题 = 糖果胶囊标签 */
QLabel#cardTitle {
    font-family: @FONT_DISPLAY@;
    font-size: 13px;
    font-weight: 700;
    color: @ACCENT_D@;
    background: @ACCENT_SOFT@;
    border: 1px solid #ffd0e6;
    border-radius: 11px;
    padding: 4px 14px;
    letter-spacing: 1px;
}
QLabel#hint {
    font-size: 12px;
    color: @TEXT_DIM@;
}
QLabel#summaryChip {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #fff0f7, stop:1 #f3ecff);
    color: @ACCENT_D@;
    border: 1px solid #ffc9e3;
    border-radius: 14px;
    padding: 5px 16px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
}
/* 顶栏主题切换器:半透明白底融入樱空顶栏 */
QComboBox#themePicker {
    background: rgba(255, 255, 255, 0.75);
    color: @HEADER_TEXT@;
    border: 1px solid #ffffff;
    border-radius: 12px;
    padding: 5px 12px;
    min-width: 132px;
    font-weight: 600;
}
QComboBox#themePicker:hover { background: #ffffff; border-color: @ACCENT_H@; }
QComboBox#themePicker::down-arrow { border-top-color: @HEADER_TEXT@; }

/* ---- 卡片 / 顶栏 / 缎带 ---- */
QFrame#card {
    background: @SURFACE@;
    border: 1px solid @BORDER@;
    border-top: 3px solid @ACCENT_H@;   /* 顶部樱粉压条 = 贴纸感 */
    border-radius: 18px;
}
QFrame#headerBar {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 @HEADER_A@, stop:0.5 @HEADER_B@, stop:1 @HEADER_C@);
    border: none;
    border-bottom: 2px solid #ffc9e3;
}
QFrame#accentLine {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @ACCENT@, stop:0.4 @ACCENT_2@, stop:0.75 @ACCENT_3@, stop:1 transparent);
    border: none;
}

/* ---- 按钮(胶囊):次级=薰衣草紫,主按钮=樱粉→紫糖果,ghost=粉边 ---- */
QPushButton {
    background: @SURFACE@;
    border: 1px solid #d9c8ff;
    border-radius: 16px;
    padding: 7px 18px;
    font-weight: 600;
    color: #7c5cd6;
}
QPushButton:hover {
    background: #f4efff;
    border-color: @ACCENT_2@;
    color: #6b46c9;
}
QPushButton:pressed {
    background: #eae2ff;
}
QPushButton:disabled {
    color: @TEXT_FAINT@;
    background: #fbf7fa;
    border-color: #f1e6ee;
}
QPushButton:focus {
    outline: none;
    border-color: @ACCENT@;
}
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #ffb3d9, stop:0.5 #f7a8d8, stop:1 #c7a9ff);
    border: 2px solid #ffffff;
    border-radius: 19px;
    color: #4a2140;
    font-family: @FONT_DISPLAY@;
    font-weight: 800;
    font-size: 15px;
    letter-spacing: 3px;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #ff9ec9, stop:0.5 #f191cb, stop:1 #b992ff);
}
QPushButton#primary:pressed {
    background: @ACCENT@;
    color: #ffffff;
}
QPushButton#primary:disabled {
    background: #f6eef4;
    border-color: #ffffff;
    color: @TEXT_FAINT@;
}
QPushButton#primarySmall {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #f191cb, stop:1 #b992ff);
    border: none;
    border-radius: 16px;
    color: #ffffff;
    font-weight: 700;
}
QPushButton#primarySmall:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #ff9ec9, stop:1 #a97fff);
}
QPushButton#primarySmall:pressed { background: @ACCENT@; }
QPushButton#primarySmall:disabled { background: #f6eef4; color: @TEXT_FAINT@; }
QPushButton#danger {
    background: #ffe3ea;
    border: 1px solid @ERR_RED@;
    color: @ERR_RED@;
    font-weight: 600;
}
QPushButton#danger:hover {
    background: @ERR_RED@;
    color: #ffffff;
}
QPushButton#danger:disabled {
    background: #fbf7fa;
    border-color: #f1e6ee;
    color: @TEXT_FAINT@;
}
QPushButton#ghost {
    background: @SURFACE@;
    border: 1px solid @BORDER_HI@;
    color: @TEXT_DIM@;
}
QPushButton#ghost:hover {
    background: @SURFACE_3@;
    border-color: @ACCENT@;
    color: @ACCENT_D@;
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

/* ---- 输入框(白色对话气泡) ---- */
QPlainTextEdit, QLineEdit {
    background: @SURFACE_2@;
    border: 2px solid #ffe0ef;
    border-radius: 15px;
    padding: 9px 12px;
    color: @TEXT@;
    font-family: @FONT_MONO@;
    selection-background-color: @ACCENT_H@;
    selection-color: #ffffff;
}
QPlainTextEdit:focus, QLineEdit:focus {
    border: 2px solid @ACCENT@;
    background: @SURFACE@;
}
QPlainTextEdit:disabled, QLineEdit:disabled {
    background: #fbf7fa;
    color: @TEXT_FAINT@;
    border-color: #f3e8f0;
}

QComboBox {
    background: @SURFACE_2@;
    border: 2px solid #ffe0ef;
    border-radius: 15px;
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
    border-top: 6px solid @ACCENT@;
    margin-right: 9px;
}
QComboBox QAbstractItemView {
    background: @SURFACE@;
    border: 1px solid @BORDER_HI@;
    border-radius: 10px;
    padding: 5px;
    color: @TEXT@;
    selection-background-color: @ACCENT_SOFT@;
    selection-color: @ACCENT_D@;
    outline: none;
}

/* ---- 表格 ---- */
QTableWidget, QTableView {
    background: @SURFACE@;
    alternate-background-color: #fdf6fb;
    border: 2px solid #ffe9f4;
    border-radius: 16px;
    gridline-color: @GRID@;
    selection-background-color: @ACCENT_SOFT@;
    selection-color: @TEXT@;
    color: @TEXT@;
}
QTableWidget::item {
    padding: 5px 8px;
    border: none;
}
QTableWidget::item:hover {
    background: #fff4fa;
}
QTableWidget::item:selected {
    background: @ACCENT_SOFT@;
    color: @ACCENT_D@;
}
QHeaderView::section {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #ffd6ec, stop:1 #e4d4ff);
    color: #6b3f76;
    font-weight: 700;
    letter-spacing: 1px;
    border: none;
    border-right: 1px solid #ffe4f3;
    border-bottom: 2px solid @ACCENT@;
    padding: 9px 8px;
}
QHeaderView::section:hover {
    color: @ACCENT_D@;
}
QTableCornerButton::section {
    background: #ffd6ec;
    border: none;
}

/* ---- 进度条 ---- */
QProgressBar {
    background: #f9e8f3;
    border: 1px solid #fbe0ee;
    border-radius: 6px;
    height: 10px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 @ACCENT@, stop:0.55 @ACCENT_2@, stop:1 @ACCENT_3@);
    border-radius: 5px;
}

/* ---- 滚动条 ---- */
QScrollBar:vertical {
    background: transparent;
    width: 11px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #f2cfe3;
    border-radius: 5px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover { background: @ACCENT_H@; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal {
    background: transparent;
    height: 11px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: #f2cfe3;
    border-radius: 5px;
    min-width: 30px;
}
QScrollBar::handle:horizontal:hover { background: @ACCENT_H@; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---- 弹窗 / 提示 / 分隔条 ---- */
QToolTip {
    background: @SURFACE@;
    color: @TEXT@;
    border: 1px solid @ACCENT_H@;
    border-radius: 8px;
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
QSplitter::handle:hover { background: rgba(255, 127, 176, 0.35); }
QMenu {
    background: @SURFACE@;
    border: 1px solid @BORDER_HI@;
    padding: 5px;
}
QMenu::item { padding: 6px 18px; border-radius: 8px; }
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
    """'#ff7fb0' + 0.16 → 'rgba(255,127,176,0.16)'(QSS 可用)。"""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha:g})"


# 状态 → 行文本颜色(浅底可读的深彩调)
STATUS_COLORS = {
    "已到港": OK_GREEN,
    "预计到港": WARN_ORANGE,
    "无到港事件": BLUE,
    "未查到该单": GRAY,
    "查询失败": ERR_RED,
}

# 状态 → 单元格底色(粉彩不透明色块 = 糖果徽章)
STATUS_BG = {
    "已到港": "#d8f7ec",
    "预计到港": "#fdeed3",
    "无到港事件": "#dcecfd",
    "未查到该单": "#eef1f6",
    "查询失败": "#ffe0ea",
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
