"""离屏渲染主窗口与详情弹窗为 PNG,用于界面检查。

用法: .venv\\Scripts\\python render_preview.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication

from tracktool.adapters import ADAPTERS
from tracktool.models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from tracktool.ui.main_window import MainWindow
from tracktool.ui.styles import QSS


def sample_record(qid: str, status: TrackStatus, eta: str, vessel: str, sched: bool = True) -> TrackRecord:
    rec = TrackRecord(
        query_id=qid,
        source_key="sinokor",
        status=status,
        vessel_voyage=vessel,
        service="FEM / 13天",
        pol="Penang / NBCT (North Butterworth Container Terminal)",
        etd="2026-08-29 12:00",
        pod="Shanghai / WAIGAOQIAO PIER #5",
        eta=eta,
        eta_scheduled=sched,
        containers=[ContainerInfo(number="GCXU0000001", type_size="40HQ DRY", coc_soc="COC", full_empty="Full", qty=1)],
        events=[
            TrackEvent(label="提箱", reference="GCXU0000001", location="EXAMPLE LOGISTICS CO., LTD.", datetime="2026-08-13 09:47"),
            TrackEvent(label="重箱进场", reference="GCXU0000001", location="NBCT (North Butterworth Container Terminal)", datetime="2026-08-19 10:26"),
            TrackEvent(label="开船", reference=vessel, location="NBCT (North Butterworth Container Terminal)", datetime="2026-08-29 12:00"),
            TrackEvent(label="预计到港" if sched else "实际到港", reference=vessel, location="WAIGAOQIAO PIER #5", datetime=eta),
        ],
        message="" if status not in (TrackStatus.ERROR, TrackStatus.NOT_FOUND) else "网络超时,已重试 3 次仍失败",
    )
    return rec


def main() -> int:
    out_dir = Path(__file__).resolve().parent / "output"
    out_dir.mkdir(exist_ok=True)
    app = QApplication([])
    app.setStyleSheet(QSS)   # QSS 现在统一在 app 级套用(main.py 同款),窗口不再重复
    win = MainWindow()
    win.resize(1280, 760)
    win.show()

    samples = [
        sample_record("SNKO000000000001", TrackStatus.OK_SCHEDULED, "2026-09-11 22:30", "QINGDAO VOYAGER / 2606N"),
        sample_record("SNKO000000000002", TrackStatus.OK_ARRIVED, "2026-09-07 09:00", "SAWASDEE ALTAIR / 2607N", sched=False),
        sample_record("SNKO000000000003", TrackStatus.OK_SCHEDULED, "2026-09-11 22:30", "QINGDAO VOYAGER / 2606N"),
        sample_record("SNKO000000000004", TrackStatus.OK_ARRIVED, "2026-09-07 09:00", "SAWASDEE ALTAIR / 2607N", sched=False),
        sample_record("SNKO000000000005", TrackStatus.OK_SCHEDULED, "2026-09-11 22:30", "QINGDAO VOYAGER / 2606N"),
        sample_record("SNKO000000000006", TrackStatus.NOT_FOUND, "", "", sched=False),
        sample_record("SNKO000000000007", TrackStatus.ERROR, "", "", sched=False),
    ]
    for rec in samples:
        win._on_record(rec)
    win._finish_query()
    app.processEvents()

    png = out_dir / "ui_preview_main.png"
    win.grab().save(str(png))
    print("saved:", png)

    # 详情弹窗预览
    from tracktool.ui.detail_dialog import DetailDialog

    dlg = DetailDialog(samples[0])
    dlg.show()
    app.processEvents()
    dlg_png = out_dir / "ui_preview_detail.png"
    dlg.grab().save(str(dlg_png))
    print("saved:", dlg_png)

    # Hapag-Lloyd 数据源(显示 API Key 输入行)预览
    if win.cmb_source.count() > 1:
        win.cmb_source.setCurrentIndex(1)
        win.key_edit.setText("demo-key-********")
        app.processEvents()
        hl_png = out_dir / "ui_preview_hl_source.png"
        win.grab().save(str(hl_png))
        print("saved:", hl_png)

    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
