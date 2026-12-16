"""进程内 TTL 缓存与执行器缓存链路回归。"""
from __future__ import annotations

from unittest.mock import patch

from tracktool.adapters.base import BaseAdapter
from tracktool.cache import RESULT_CACHE, ResultCache
from tracktool.models import TrackRecord, TrackStatus


def test_result_cache_expiry_and_copy() -> None:
    now = [100.0]
    cache = ResultCache(clock=lambda: now[0])
    original = TrackRecord(query_id="BL1", source_key="stub", status=TrackStatus.OK_SCHEDULED,
                           message="官网结果")
    cache.put("stub", "bl1", original)
    now[0] = 101.0
    cached = cache.get("STUB", "BL1")
    assert cached is not None and cached.cache_hit
    assert cached.cache_stored_at
    assert "本地缓存(1 秒前)" in cached.message
    cached.message = "外部修改"
    assert cache.get("stub", "BL1").message.startswith("本地缓存")
    assert cache.get("stub", "BL1").message.find("外部修改") < 0
    now[0] = 701.0
    assert cache.get("stub", "BL1") is None


def test_error_results_are_not_cached() -> None:
    cache = ResultCache()
    rec = TrackRecord(query_id="BL1", source_key="stub", status=TrackStatus.ERROR)
    cache.put("stub", "BL1", rec)
    assert cache.get("stub", "BL1") is None


class CacheAdapter(BaseAdapter):
    key = "cache-test"
    display_name = "缓存测试"

    def __init__(self) -> None:
        self.calls = 0
        self.sessions = 0

    def create_session(self):
        self.sessions += 1
        return super().create_session()

    def query_one(self, sid: str, session) -> TrackRecord:
        self.calls += 1
        return TrackRecord(query_id=sid, source_key=self.key, status=TrackStatus.OK_SCHEDULED)


def test_query_runner_cache_and_force_refresh() -> None:
    from tracktool.adapters import QueryRunner

    RESULT_CACHE.clear()
    adapter = CacheAdapter()
    runner = QueryRunner(adapter, interval=0, retries=1, retry_delay=0)
    first = runner.run(["BL100"])[0]
    second = runner.run(["BL100"])[0]
    assert not first.cache_hit and second.cache_hit
    assert adapter.calls == 1 and adapter.sessions == 1
    third = runner.run(["BL100"], force_refresh=True)[0]
    assert not third.cache_hit
    assert adapter.calls == 2 and adapter.sessions == 2
    RESULT_CACHE.clear()


def test_router_all_cached_skips_session_creation() -> None:
    from tracktool.router import RouterRunner

    RESULT_CACHE.clear()
    adapter = CacheAdapter()
    rec = TrackRecord(query_id="BL100", source_key=adapter.key, status=TrackStatus.OK_SCHEDULED)
    RESULT_CACHE.put(adapter.key, "BL100", rec)
    with patch("tracktool.router.identify", return_value=adapter.key), \
            patch("tracktool.router.get_adapter", return_value=adapter):
        result = RouterRunner(interval=0, retries=1, retry_delay=0).run(["BL100"])[0]
    assert result.cache_hit
    assert adapter.sessions == 0 and adapter.calls == 0
    RESULT_CACHE.clear()
