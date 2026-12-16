"""离屏渲染:主窗口(新增「🚢 船期查询」按钮)与船期弹窗,用于目视检查。

用法: .venv\\Scripts\\python render_schedule_preview.py
输出:output/ui_v7_main.png、output/ui_v7_schedule.png
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:                                          # noqa: BLE001
    pass

from PySide6.QtGui import QFont                          # noqa: E402
from PySide6.QtWidgets import QApplication                 # noqa: E402

from tracktool.ui.main_window import MainWindow           # noqa: E402
from tracktool.ui.schedule_dialog import ScheduleDialog    # noqa: E402
from tracktool.ui.styles import QSS                        # noqa: E402
from tracktool.vessels import SCHEDULE_ADAPTERS, ScheduleRunner  # noqa: E402

OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)

app = QApplication([])
# 离屏渲染时 Qt 找不到字体目录会画成方框,这里显式指定系统字体(仅影响预览图)
app.setFont(QFont("Microsoft YaHei UI", 10))
app.setStyleSheet(QSS)

win = MainWindow()
win.resize(1280, 760)
win.show()
app.processEvents()
p1 = OUT / "ui_v7_main.png"
win.grab().save(str(p1))
print("saved:", p1, "| 船期按钮存在:", hasattr(win, "btn_schedule"))

dlg = ScheduleDialog(win)
dlg.resize(1040, 640)
dlg.show()
app.processEvents()

# 真跑一次(纯 HTTP)填充表格,便于看真实观感
rec = ScheduleRunner(SCHEDULE_ADAPTERS[0]).run("ZIM OPAL", "12")
dlg._on_done(rec)
app.processEvents()
p2 = OUT / "ui_v7_schedule.png"
dlg.grab().save(str(p2))
print("saved:", p2, "| 行数:", dlg.table.rowCount(), "| 状态:", dlg.lbl_status.text()[:60])
dlg.shutdown()          # 等后台线程收工,避免 QThread 告警
dlg.close()
app.processEvents()
app.quit()
