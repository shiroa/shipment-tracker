"""浏览器进程生命周期回归；不启动真实浏览器。"""
from __future__ import annotations

from tracktool import browser


class _DummyProcess:
    def __init__(self, args):
        self.args = args
        self.terminated = False
        self.killed = False
        self.wait_timeouts = []

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout):
        self.wait_timeouts.append(timeout)
        return 0

    def kill(self):
        self.killed = True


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
    args = created["process"].args
    assert "--do-not-de-elevate" in args
    assert "--remote-debugging-address=127.0.0.1" in args
    assert f"--remote-allow-origins={browser._CDP_ORIGIN}" in args
    assert "--remote-allow-origins=*" not in args

    bridge.stop()
    assert created["process"].terminated
    assert created["process"].wait_timeouts == [5]


def test_cdp_uses_loopback_origin(monkeypatch) -> None:
    captured = {}

    class DummySocket:
        def close(self):
            pass

    def connect(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return DummySocket()

    monkeypatch.setattr(browser.websocket, "create_connection", connect)
    cdp = browser.CDP("ws://127.0.0.1:9401/devtools/page/test")
    assert captured["origin"] == browser._CDP_ORIGIN
    assert captured["timeout"] == 60
    cdp.close()


def test_start_failure_cleans_up_browser(tmp_path, monkeypatch) -> None:
    created = {}

    def popen(args):
        created["process"] = _DummyProcess(args)
        return created["process"]

    def fail_connection(*_args, **_kwargs):
        raise OSError("offline")

    monkeypatch.setattr(browser, "find_browser", lambda: "browser.exe")
    monkeypatch.setattr(browser.subprocess, "Popen", popen)
    monkeypatch.setattr(browser.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(browser.urllib.request, "urlopen", fail_connection)
    bridge = browser.BrowserBridge(profile_dir=tmp_path / "profile")
    try:
        bridge.start()
    except RuntimeError as e:
        assert "无法连接浏览器调试端口" in str(e)
    else:
        raise AssertionError("启动失败应抛 RuntimeError")
    assert created["process"].terminated
    assert created["process"].wait_timeouts == [5]
    assert bridge.proc is None and bridge.cdp is None


def test_stop_kills_process_after_wait_timeout() -> None:
    class SlowProcess(_DummyProcess):
        def wait(self, timeout):
            self.wait_timeouts.append(timeout)
            if len(self.wait_timeouts) == 1:
                raise browser.subprocess.TimeoutExpired("browser", timeout)
            return 0

    bridge = browser.BrowserBridge(profile_dir="unused", chrome_path="browser.exe")
    proc = SlowProcess([])
    bridge.proc = proc
    bridge.stop()
    assert proc.terminated and proc.killed
    assert proc.wait_timeouts == [5, 2]
    assert bridge.proc is None
