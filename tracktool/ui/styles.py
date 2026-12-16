"""主题入口 —— 换肤的唯一开关。

默认主题:**航海风「航运工作台」**(`theme_marine.py`)——货代场景的主推形象。
可选主题:二次元「马卡龙」(`theme_anime.py`)、深色科技风「指挥中心」(`theme_dark_tech.py`)。

切换方式(三选一,都不需要改任何界面代码):
  1. 界面右上角「主题」下拉框,即切即换,选择会记住(写入 QSettings);
  2. 设环境变量:`set TRACKTOOL_THEME=dark_tech`(Windows)再启动 —— 优先级高于记住的选择;
  3. 代码里调 `set_theme("dark_tech")`。

每个主题模块都导出同一组名字(QSS / 调色板常量 / MONO_FAMILIES / STATUS_* / rgba /
status_color)。本模块在 import 时与 `set_theme()` 时都会把这些名字搬到本模块命名空间,
因此 `from . import styles` 后通过 `styles.QSS` / `styles.STATUS_COLORS` 访问的调用方
(main_window.py / detail_dialog.py)在主题切换时自动读到新值。

⚠ 调用方请用 `from . import styles` + `styles.XXX` 的方式引用(运行时取值),
不要 `from .styles import XXX`(import 时绑定的是旧主题的值,切换后不会更新)。
"""
from __future__ import annotations

import importlib
import os
import warnings

# 主题 key → (模块名, 下拉框显示名)
THEMES: dict[str, tuple[str, str]] = {
    "marine": ("theme_marine", "⚓ 航运工作台"),
    "anime": ("theme_anime", "🌸 二次元马卡龙"),
    "dark_tech": ("theme_dark_tech", "🌃 深色科技风"),
}

THEME = "marine"         # 当前主题 key(set_theme 会更新)
THEME_MODULE = ""        # 当前主题模块名(便于排查)


def set_theme(name: str) -> str:
    """切换主题:把目标主题模块导出的名字搬进本模块命名空间。返回实际生效的主题 key。"""
    global THEME, THEME_MODULE
    key = (name or "marine").strip().lower()
    if key not in THEMES:
        warnings.warn(
            f"未知主题名 {name!r}(可选: {tuple(THEMES)}),已回退默认主题 marine",
            stacklevel=2,
        )
        key = "marine"
    mod = importlib.import_module(f".{THEMES[key][0]}", __package__)
    globals().update({_n: getattr(mod, _n) for _n in mod.__all__})
    THEME = key
    THEME_MODULE = mod.__name__
    return key


# 启动主题:环境变量优先,否则默认 marine(界面里记住的选择由 main_window 在启动时应用)
set_theme(os.environ.get("TRACKTOOL_THEME") or "marine")
