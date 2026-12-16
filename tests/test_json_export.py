"""JSON 系统对接导出回归。"""
from __future__ import annotations

import json

from tracktool.export import (
    JSON_SCHEMA_VERSION, export_json,
    export_voyage_json, tracking_payload, voyage_payload,
)
from tracktool.models import (
    PortCall, ScheduleStatus, ShipmentLeg, TrackEvent, TrackRecord, TrackStatus,
    VoyageRecord,
)


def _tracking_record() -> TrackRecord:
    return TrackRecord(
        query_id="提单-中文", source_key="stub", status=TrackStatus.OK_SCHEDULED,
        events=[TrackEvent(label="装船", reference="船 / 1", location="上海",
                           datetime="2026-11-01 08:00")],
        legs=[ShipmentLeg(seq=1, origin="上海", destination="宁波")],
    )


def test_tracking_json_schema_and_unicode(tmp_path) -> None:
    rec = _tracking_record()
    payload = tracking_payload([rec])
    assert payload["schema_version"] == JSON_SCHEMA_VERSION
    assert payload["data_type"] == "tracking"
    assert payload["count"] == 1 and payload["generated_at"]
    row = payload["records"][0]
    assert row["query_id"] == "提单-中文"
    assert row["status"] == "预计到港"
    assert row["legs"][0]["origin"] == "上海"
    assert row["latest_status"] == "装船"
    assert row["latest_event"]["location"] == "上海"

    path = export_json([rec], tmp_path / "tracking.json")
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    loaded = json.loads(raw.decode("utf-8"))
    assert loaded == payload | {"generated_at": loaded["generated_at"]}


def test_voyage_json_schema(tmp_path) -> None:
    rec = VoyageRecord(
        query_vessel="ZIM OPAL", source_key="zim", status=ScheduleStatus.OK,
        vessel_name="ZIM OPAL", voyage_no="12",
        port_calls=[PortCall(seq=1, port_name="上海", arrival="2026-11-01")],
    )
    payload = voyage_payload(rec)
    assert payload["data_type"] == "schedule"
    assert payload["records"][0]["status"] == "查询成功"
    assert payload["records"][0]["port_calls"][0]["port_name"] == "上海"
    path = export_voyage_json(rec, tmp_path / "schedule.json")
    assert json.loads(path.read_text(encoding="utf-8"))["count"] == 1
