"""SQLite 历史、关注和健康指标回归。"""
from __future__ import annotations

from tracktool.history import HistoryStore
from tracktool.models import ShipmentLeg, TrackEvent, TrackRecord, TrackStatus


def _record(status: TrackStatus, *, cache_hit: bool = False, error_kind: str = "") -> TrackRecord:
    return TrackRecord(
        query_id="BL100", source_key="stub", source_name="测试船司", status=status,
        eta="2026-12-01", vessel_voyage="A / 1 → B / 2", message="延误 1 天",
        events=[TrackEvent(label="装船", reference="A / 1", location="上海", datetime="2026-11-01")],
        legs=[ShipmentLeg(seq=1), ShipmentLeg(seq=2)],
        cache_hit=cache_hit, query_duration_ms=125, error_kind=error_kind,
    )


def test_history_summary_health_and_watchlist(tmp_path) -> None:
    store = HistoryStore(tmp_path / "history.db")
    try:
        store.add_record(_record(TrackStatus.OK_SCHEDULED))
        store.add_record(_record(TrackStatus.OK_ARRIVED, cache_hit=True))
        store.add_record(_record(TrackStatus.ERROR, error_kind="RateLimitError"))

        assert store.summary() == {
            "total": 1, "arrived": 0, "scheduled": 0, "errors": 1,
            "transshipments": 1, "eta_changed": 1,
        }
        assert store.history(text="BL100")[0]["error_kind"] == "RateLimitError"
        assert store.history(status="已到港")[0]["status"] == "已到港"

        health = store.health()[0]
        assert health["queries"] == 3 and health["cache_hits"] == 1
        assert health["successes"] == 2 and health["errors"] == 1
        assert health["rate_limits"] == 1 and health["avg_duration_ms"] == 125.0
        assert store.cache_summary() == {"queries": 3, "cache_hits": 1, "avg_duration_ms": 125.0}

        store.add_watch(_record(TrackStatus.OK_ARRIVED), note="重点客户")
        assert store.watchlist()[0]["note"] == "重点客户"
        store.remove_watch("BL100", "stub")
        assert store.watchlist() == []

        store.add_watch(_record(TrackStatus.OK_ARRIVED))
        store.clear_history()
        assert store.history() == []
        assert len(store.watchlist()) == 1
    finally:
        store.close()


def test_history_persists_between_connections(tmp_path) -> None:
    path = tmp_path / "history.db"
    first = HistoryStore(path)
    first.add_record(_record(TrackStatus.OK_ARRIVED))
    first.close()
    second = HistoryStore(path)
    try:
        assert second.summary()["arrived"] == 1
    finally:
        second.close()
