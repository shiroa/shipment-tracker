"""扩展追踪字段与导出的离线回归。"""
from __future__ import annotations

from openpyxl import load_workbook

from tracktool.export import _EXPORT_COLUMNS, export_csv, export_excel, export_record_row
from tracktool.models import ShipmentLeg, TrackEvent, TrackRecord, TrackStatus


def _record() -> TrackRecord:
    return TrackRecord(
        query_id="BL123", source_key="stub", source_name="测试源",
        status=TrackStatus.OK_SCHEDULED,
        receipt="收货地", delivery="交付地", source_updated_at="2026-11-16 10:00",
        vessel_voyage="A / 1 → B / 2",
        events=[
            TrackEvent(label="装船", reference="A / 1", location="上海", datetime="2026-11-01 08:00"),
            TrackEvent(label="预计到港", reference="B / 2", location="宁波",
                       datetime="2026-11-20 08:00", raw_label="Estimated Arrival"),
        ],
        legs=[ShipmentLeg(seq=1), ShipmentLeg(seq=2)],
    )


def test_latest_event_ignores_planned_events() -> None:
    rec = _record()
    assert rec.latest_status == "装船"
    assert rec.latest_location == "上海"
    assert rec.latest_event_time == "2026-11-01 08:00"
    assert rec.transshipment_count == 1


def test_extended_export_contains_tracking_details(tmp_path) -> None:
    rec = _record()
    values = export_record_row(rec)
    assert len(values) == len(_EXPORT_COLUMNS)
    assert values[-7:] == [
        "装船", "上海", "2026-11-01 08:00", "1", "收货地", "交付地", "2026-11-16 10:00",
    ]

    csv_path = export_csv([rec], tmp_path / "tracking.csv")
    assert "最新动态" in csv_path.read_text(encoding="utf-8-sig").splitlines()[0]

    xlsx_path = export_excel([rec], tmp_path / "tracking.xlsx")
    wb = load_workbook(xlsx_path, read_only=True)
    try:
        ws = wb.active
        headers = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
        assert headers == [c[0] for c in _EXPORT_COLUMNS]
        assert ws.max_column == len(_EXPORT_COLUMNS)
    finally:
        wb.close()
