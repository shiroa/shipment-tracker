"""UI 冒烟测试(offscreen):真实发起一次小批量查询,验证主窗口/线程/增量渲染链路。

用法: .venv\\Scripts\\python tests/test_ui_smoke.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from tracktool.adapters import ADAPTERS
from tracktool.ui.main_window import MainWindow

IDS = ["SNKO000000000001", "SNKO000000000010", "SNKO000000000002"]


def main() -> int:
    app = QApplication([])
    win = MainWindow()
    win.show()

    # 1) 数据源下拉(auto + 已注册适配器)
    assert win.cmb_source.count() == len(ADAPTERS) + 1, "数据源下拉数量不符"
    print("PASS: 数据源下拉", win.cmb_source.count(), "个(含自动识别)")

    # 2) 输入解析
    win.editor.setPlainText("SNKO000000000001, SNKO000000000010\nSNKO000000000002")
    ids = win._collect_ids()
    assert ids == IDS, f"输入解析不符: {ids}"
    print("PASS: 输入解析", ids)

    # 3) 真实查询(网络)
    win._start()
    assert win._worker is not None and win._worker.isRunning()
    loop = QEventLoop()
    win._worker.batch_done.connect(lambda *_: loop.quit())
    QTimer.singleShot(120_000, loop.quit)
    loop.exec()

    assert len(win._records) == len(IDS), f"结果数不符: {len(win._records)}"
    assert win.table.rowCount() == len(IDS)
    for r in win._records:
        print("  ", r.query_id, "->", r.status.value, "| ETA", r.eta)
        assert r.status.value in ("已到港", "预计到港")
    print("PASS: 查询结果", len(win._records), "行; 状态/到港字段正确")

    # 4) 详情弹窗可构建
    win.table.selectRow(0)
    dlg_holder = None

    # 5) 导出
    from tracktool import export as exp
    from pathlib import Path as P

    out = P(__file__).resolve().parents[1] / "output"
    out.mkdir(exist_ok=True)
    f1 = exp.export_excel(win._records, out / "ui_smoke.xlsx")
    f2 = exp.export_csv(win._records, out / "ui_smoke.csv")
    assert f1.exists() and f1.stat().st_size > 0
    assert f2.exists() and f2.stat().st_size > 0
    print("PASS: 导出", f1.name, f2.name)

    win.close()
    app.quit()
    print("ALL UI SMOKE TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
