"""船期弹窗 UI 冒烟测试:各船期源走一遍真实查询(含 QThread worker 与表格渲染)。

默认跳过"浏览器型"数据源(会弹 Chrome,太重),只校验它的界面提示与补全缓存;
加 `--all` 则连浏览器型也真跑一遍。

用法: .venv\\Scripts\\python tests/test_ui_schedule_smoke.py [--all]
输出:output/ui_v8_schedule_<key>.png
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:                                        # noqa: BLE001
    pass

from PySide6.QtWidgets import QApplication                 # noqa: E402

from tracktool.ui.schedule_dialog import ScheduleDialog    # noqa: E402
from tracktool.ui.styles import QSS                        # noqa: E402
from tracktool.vessels import SCHEDULE_ADAPTERS            # noqa: E402

OUT = ROOT / "output"


def main() -> int:
    OUT.mkdir(exist_ok=True)
    app = QApplication([])
    app.setStyleSheet(QSS)
    dlg = ScheduleDialog()
    dlg.show()
    app.processEvents()

    texts = [dlg.cmb_source.itemText(i) for i in range(dlg.cmb_source.count())]
    print(f"船期数据源下拉:{len(texts)} 项 → {texts}")
    assert len(texts) == len(SCHEDULE_ADAPTERS) >= 3, texts

    fail = 0
    run_browser = "--all" in sys.argv
    for i, ad in enumerate(SCHEDULE_ADAPTERS):
        dlg.cmb_source.setCurrentIndex(i)
        app.processEvents()
        # 浏览器型数据源:默认只校验界面提示(真跑要弹 Chrome,交给 test_hapag_schedule.py)
        if ad.uses_browser and not run_browser:
            hint = dlg.lbl_status.text()
            print(f"  {ad.display_name:34s} 跳过实查(浏览器桥);界面提示:{hint[:60]}")
            assert "Chrome" in hint, f"{ad.key} 切到该源时应在界面提示会弹 Chrome:{hint}"
            assert isinstance(ad.suggest("ROTTER"), list), "补全应走缓存且不报错"
            continue
        dlg.inp_vessel.blockSignals(True)
        dlg.inp_vessel.setCurrentText(ad.example_vessel)
        dlg.inp_vessel.blockSignals(False)
        dlg.inp_voyage.setText(ad.example_voyage)
        app.processEvents()

        def _run_query() -> None:
            dlg._query()                   # 走真实链路(QThread)
            deadline = time.time() + (180 if ad.uses_browser else 60)
            while (dlg._worker is not None and dlg._worker.isRunning()) and time.time() < deadline:
                app.processEvents()
                time.sleep(0.1)
            app.processEvents()
            dlg.shutdown()

        _run_query()
        # 示例航次过期时留空再查一次,不写死随时间变化的航次。
        if "查询成功" not in dlg.lbl_status.text() and ad.example_voyage:
            print(f"  {ad.key}:示例航次 {ad.example_voyage!r} 已过期 → 留空重试")
            dlg.inp_voyage.setText("")
            app.processEvents()
            _run_query()

        rows = dlg.table.rowCount()
        status = dlg.lbl_status.text()
        print(f"  {ad.display_name:26s} 行数={rows:2d} 状态={status[:46]}")
        assert rows > 0, f"{ad.key} 没渲染出行:{status}"
        assert "查询成功" in status, f"{ad.key} 状态异常:{status}"
        png = OUT / f"ui_v8_schedule_{ad.key}.png"
        dlg.grab().save(str(png))
        print(f"    截图:{png.name}")

    dlg.close()
    app.processEvents()
    print("\nALL SCHEDULE UI SMOKE TESTS PASSED" if not fail else "FAILED")
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
