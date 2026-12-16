"""第三方前端键配置测试:仓库不内置 ZIM / Maersk 键。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tracktool.adapters.base import AccessDeniedError, AdapterError  # noqa: E402
from tracktool.adapters.maersk import MaerskAdapter                     # noqa: E402
from tracktool.adapters.zim import ZimAdapter                           # noqa: E402
from tracktool.keys import (                                           # noqa: E402
    MAERSK_KEY_ENV, ZIM_KEY_ENV, maersk_consumer_key, zim_subscription_key,
)
from tracktool.vessels.base import ScheduleError                        # noqa: E402
from tracktool.vessels.zim_schedule import ZimScheduleAdapter           # noqa: E402


class _NoRequest:
    def __init__(self) -> None:
        self.calls = []

    def get(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        raise AssertionError("缺少键时不应发起请求")


def test_key_helpers_prefer_explicit_and_env(monkeypatch) -> None:
    monkeypatch.delenv(ZIM_KEY_ENV, raising=False)
    monkeypatch.delenv(MAERSK_KEY_ENV, raising=False)
    assert zim_subscription_key() == ""
    assert maersk_consumer_key() == ""
    monkeypatch.setenv(ZIM_KEY_ENV, " env-zim ")
    monkeypatch.setenv(MAERSK_KEY_ENV, " env-maersk ")
    assert zim_subscription_key() == "env-zim"
    assert zim_subscription_key(" explicit ") == "explicit"
    assert maersk_consumer_key() == "env-maersk"
    assert maersk_consumer_key(" explicit ") == "explicit"


def test_zim_requires_subscription_key(monkeypatch) -> None:
    monkeypatch.delenv(ZIM_KEY_ENV, raising=False)
    session = _NoRequest()
    with pytest.raises(AccessDeniedError) as excinfo:
        ZimAdapter().query_one("ZIMUTST0000001", session)
    assert ZIM_KEY_ENV in str(excinfo.value)
    assert session.calls == []


def test_zim_uses_env_key(monkeypatch) -> None:
    monkeypatch.setenv(ZIM_KEY_ENV, "test-zim-key")
    captured = {}

    class _Resp:
        status_code = 401
        text = ""

    class _Session:
        def get(self, url, params=None, timeout=None):
            captured.update(params or {})
            return _Resp()

    with pytest.raises(AdapterError) as excinfo:
        ZimAdapter().query_one("ZIMUTST0000001", _Session())
    assert captured["subscription-key"] == "test-zim-key"
    assert ZIM_KEY_ENV in str(excinfo.value)


def test_zim_schedule_requires_subscription_key(monkeypatch) -> None:
    monkeypatch.delenv(ZIM_KEY_ENV, raising=False)
    session = _NoRequest()
    with pytest.raises(ScheduleError) as excinfo:
        ZimScheduleAdapter._get(session, "https://example.invalid", {})
    assert ZIM_KEY_ENV in str(excinfo.value)
    assert session.calls == []


def test_maersk_uses_spa_capture_without_key(monkeypatch) -> None:
    monkeypatch.delenv(MAERSK_KEY_ENV, raising=False)
    adapter = MaerskAdapter()
    calls = []
    monkeypatch.setattr(adapter, "_warmup", lambda *a, **k: calls.append("warmup"))
    monkeypatch.setattr(adapter, "_fetch_in_page", lambda *a, **k: calls.append("direct"))
    monkeypatch.setattr(adapter, "_fetch_via_spa",
                        lambda *a, **k: calls.append("spa") or json.dumps({"ok": True}))
    assert adapter._fetch_json(object(), "900000003") == {"ok": True}
    assert calls == ["spa"]


def test_maersk_uses_direct_fetch_with_env_key(monkeypatch) -> None:
    monkeypatch.setenv(MAERSK_KEY_ENV, "test-maersk-key")
    adapter = MaerskAdapter()
    calls = []
    monkeypatch.setattr(adapter, "_warmup",
                        lambda *a, **k: calls.append(("warmup", k.get("force", False))))
    monkeypatch.setattr(adapter, "_fetch_in_page",
                        lambda session, sid, key: calls.append(("direct", key))
                        or {"status": 200, "body": json.dumps({"ok": True})})
    monkeypatch.setattr(adapter, "_fetch_via_spa", lambda *a, **k: calls.append("spa") or "")
    assert adapter._fetch_json(object(), "900000003") == {"ok": True}
    assert calls == [("warmup", False), ("direct", "test-maersk-key")]
