"""浏览器进程生命周期回归；不启动真实浏览器。"""
from __future__ import annotations

from tracktool import browser


class _DummyProcess:
    def __init__(self, args):
        self.args = args
        self.terminated = False

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True


class _DummyResponse:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def read(self):
        return b'[{"type":"page","webSocketDebuggerUrl":"ws://example.invalid"}]'


class _DummyCDP:
    def __init__(self, _url):
        pass

    def call(self, *_args, **_kwargs):
        return {}

    def close(self):
        pass


def test_launch_prevents_elevated_chrome_relaunch(tmp_path, monkeypatch) -> None:
    created = {}

    def popen(args):
        created["process"] = _DummyProcess(args)
        return created["process"]

    monkeypatch.setattr(browser, "find_browser", lambda: "browser.exe")
    monkeypatch.setattr(browser.subprocess, "Popen", popen)
    monkeypatch.setattr(browser.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(browser.urllib.request, "urlopen", lambda *_args, **_kwargs: _DummyResponse())
    monkeypatch.setattr(browser, "CDP", _DummyCDP)

    bridge = browser.BrowserBridge(profile_dir=tmp_path / "profile")
    bridge.start()
    assert "--do-not-de-elevate" in created["process"].args

    bridge.stop()
    assert created["process"].terminated
