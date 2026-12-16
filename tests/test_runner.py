"""单号查询共用重试逻辑的离线回归。"""
from __future__ import annotations

from unittest.mock import patch

from tracktool.adapters.base import (
    AdapterError, BaseAdapter, NotFoundError, query_with_retry,
)
from tracktool.models import TrackRecord, TrackStatus


class StubAdapter(BaseAdapter):
    key = "stub"
    display_name = "离线测试源"
    home_url = "https://example.test/"

    def __init__(self, outcomes: list) -> None:
        self.outcomes = outcomes
        self.calls = 0

    def query_one(self, sid: str, session) -> TrackRecord:
        outcome = self.outcomes[min(self.calls, len(self.outcomes) - 1)]
        self.calls += 1
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_success_fills_record_metadata() -> None:
    adapter = StubAdapter([TrackRecord(query_id="", source_key="", status=TrackStatus.OK_SCHEDULED)])
    rec = query_with_retry(adapter, "BL123", object(), retries=3, retry_delay=0)
    assert rec.status is TrackStatus.OK_SCHEDULED
    assert rec.query_id == "BL123"
    assert rec.source_key == "stub"
    assert rec.source_name == "离线测试源"
    assert rec.detail_url == "https://example.test/"
    assert adapter.calls == 1


def test_not_found_does_not_retry() -> None:
    adapter = StubAdapter([NotFoundError("无此单")])
    rec = query_with_retry(adapter, "BL404", object(), retries=3, retry_delay=0)
    assert rec.status is TrackStatus.NOT_FOUND
    assert rec.message == "无此单"
    assert rec.detail_url == "https://example.test/"
    assert adapter.calls == 1


def test_temporary_errors_retry_until_success() -> None:
    adapter = StubAdapter([
        AdapterError("第一次失败"), AdapterError("第二次失败"),
        TrackRecord(query_id="", source_key="", status=TrackStatus.OK_SCHEDULED),
    ])
    with patch("tracktool.adapters.base.time.sleep") as sleep:
        rec = query_with_retry(adapter, "BL200", object(), retries=3, retry_delay=0.5)
    assert rec.status is TrackStatus.OK_SCHEDULED
    assert adapter.calls == 3
    assert sleep.call_count == 2


def test_final_failure_returns_error_record() -> None:
    adapter = StubAdapter([AdapterError("网站不可用")])
    with patch("tracktool.adapters.base.time.sleep") as sleep:
        rec = query_with_retry(adapter, "BL500", object(), retries=3, retry_delay=0.5)
    assert rec.status is TrackStatus.ERROR
    assert rec.message == "网站不可用"
    assert rec.error_kind == "AdapterError"
    assert rec.query_duration_ms >= 0
    assert rec.source_key == "stub"
    assert rec.source_name == "离线测试源"
    assert rec.detail_url == "https://example.test/"
    assert adapter.calls == 3
    assert sleep.call_count == 2


def test_single_source_runner_uses_shared_retry() -> None:
    from tracktool.adapters import QueryRunner

    adapter = StubAdapter([NotFoundError("无此单")])
    records = QueryRunner(adapter, interval=0, retries=3, retry_delay=0).run(["BL404"])
    assert [r.status for r in records] == [TrackStatus.NOT_FOUND]
    assert adapter.calls == 1


def test_router_runner_uses_shared_retry() -> None:
    from tracktool.router import RouterRunner

    adapter = StubAdapter([NotFoundError("无此单")])
    with patch("tracktool.router.identify", return_value="stub"), \
            patch("tracktool.router.get_adapter", return_value=adapter):
        records = RouterRunner(interval=0, retries=3, retry_delay=0).run(["BL404"])
    assert [r.status for r in records] == [TrackStatus.NOT_FOUND]
    assert adapter.calls == 1


def test_parse_error_does_not_retry() -> None:
    from tracktool.adapters.base import ParseError

    adapter = StubAdapter([ParseError("结构变化")])
    with patch("tracktool.adapters.base.time.sleep") as sleep:
        rec = query_with_retry(adapter, "BL-PARSE", object(), retries=3, retry_delay=1)
    assert rec.status is TrackStatus.ERROR
    assert adapter.calls == 1 and sleep.call_count == 0


def test_access_denied_does_not_retry() -> None:
    from tracktool.adapters.base import AccessDeniedError

    adapter = StubAdapter([AccessDeniedError("访问受限")])
    with patch("tracktool.adapters.base.time.sleep") as sleep:
        rec = query_with_retry(adapter, "BL-403", object(), retries=3, retry_delay=1)
    assert rec.status is TrackStatus.ERROR
    assert adapter.calls == 1 and sleep.call_count == 0


def test_stop_ends_current_retry_loop() -> None:
    adapter = StubAdapter([AdapterError("网络失败")])
    with patch("tracktool.adapters.base.time.sleep") as sleep:
        rec = query_with_retry(adapter, "BL-STOP", object(), retries=3, retry_delay=1,
                               should_stop=lambda: True)
    assert rec.status is TrackStatus.ERROR
    assert adapter.calls == 1 and sleep.call_count == 0


def test_retry_after_and_exponential_backoff() -> None:
    from tracktool.adapters.base import RateLimitError

    adapter = StubAdapter([RateLimitError("限流", retry_after=8), AdapterError("临时失败"),
                           TrackRecord(query_id="", source_key="")])
    with patch("tracktool.adapters.base.time.sleep") as sleep:
        query_with_retry(adapter, "BL-429", object(), retries=3, retry_delay=0.5)
    assert [call.args[0] for call in sleep.call_args_list] == [8, 1.0]
