"""浏览器桥(Real-Browser Bridge):复用本机 Chrome/Edge 打开船公司官网。

部分站点需要在本机浏览器环境中加载页面并完成网站自身的安全校验,纯 HTTP 请求无法取得数据。
本模块直接启动本机已安装的 Chrome/Edge,通过原生 CDP 读取页面、执行页面内查询。
校验由网站页面与浏览器完成;本模块不识别或破解验证码,也不伪造登录态。

本模块供"需要浏览器的数据源适配器"复用:见 adapters/hapag_lloyd_browser.py。
"""
from __future__ import annotations

import json
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Optional

import websocket

_CDP_ORIGIN = "http://127.0.0.1"

# 常见 Chrome 安装位置
_CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def find_browser() -> str:
    for p in _CHROME_CANDIDATES:
        if Path(p).exists():
            return p
    raise RuntimeError("未找到 Chrome/Edge 浏览器,请先安装")


class CDP:
    """极简 CDP 客户端(基于 WebSocket)。"""

    def __init__(self, ws_url: str, timeout: float = 60):
        self.ws = websocket.create_connection(ws_url, timeout=timeout, origin=_CDP_ORIGIN)
        self._id = 0

    def call(self, method: str, params: dict | None = None, timeout: float = 60) -> dict:
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        end = time.time() + timeout
        while time.time() < end:
            self.ws.settimeout(max(0.5, end - time.time()))
            try:
                msg = json.loads(self.ws.recv())
            except Exception:
                continue
            if msg.get("id") == mid:
                return msg
        return {"error": {"message": "timeout"}}

    def js(self, expr: str):
        r = self.call("Runtime.evaluate",
                      {"expression": expr, "returnByValue": True, "awaitPromise": True})
        res = r.get("result") or {}
        if "exceptionDetails" in res:
            return None
        return (res.get("result") or {}).get("value")

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


class BrowserBridge:
    """常驻浏览器会话:启动一次 Chrome,可反复导航。"""

    def __init__(self, port: int = 9401, profile_dir: str | Path | None = None,
                 headful: bool = True, chrome_path: Optional[str] = None,
                 no_proxy: bool = False):
        self.port = port
        # 必须用绝对路径:Chrome 收到相对 --user-data-dir 会静默退出(rc=0),调试端口起不来
        self.profile = Path(profile_dir or Path(__file__).resolve().parent.parent / ".browser_profile").resolve()
        self.headful = headful
        self.chrome_path = chrome_path or find_browser()
        # True = 该数据源忽略系统/环境代理,直连(给 Chrome 加 --no-proxy-server)。
        # 本机若跑着代理客户端(例如 127.0.0.1:7897),某些船司域名会被它挡住;
        # 马士基用这个开关;其余浏览器桥源保持系统代理不变。
        self.no_proxy = no_proxy
        self.proc: Optional[subprocess.Popen] = None
        self.cdp: Optional[CDP] = None

    # ---------- 生命周期 ----------
    def start(self) -> None:
        if self.cdp is not None:
            return
        self.profile.mkdir(parents=True, exist_ok=True)
        args = [
            self.chrome_path,
            "--remote-debugging-address=127.0.0.1",
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={self.profile}",
            f"--remote-allow-origins={_CDP_ORIGIN}",
            "--no-first-run", "--no-default-browser-check",
            "--disable-features=Translate,OptimizationHints",
            "--window-size=1400,950",
            # 避免提权启动时 Chrome 自我重启:Popen 会误报退出并丢失实际浏览器进程句柄。
            "--do-not-de-elevate",
            "about:blank",
        ]
        if self.no_proxy:
            args.insert(1, "--no-proxy-server")
        if not self.headful:
            args.insert(1, "--headless=new")
        self.proc = subprocess.Popen(args)
        try:
            time.sleep(5)
            if self.proc.poll() is not None:  # 立刻退出说明参数/环境有问题,别让调用方白等 15 秒
                raise RuntimeError(
                    f"浏览器启动失败(退出码 {self.proc.returncode})。"
                    f"常见原因:--user-data-dir 不是绝对路径、端口 {self.port} 被占用、"
                    f"或 profile 目录被另一个 Chrome 实例锁住。profile={self.profile}"
                )
            page = None
            for _ in range(10):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/list", timeout=5) as r:
                        targets = json.loads(r.read().decode())
                    page = next((t for t in targets if t.get("type") == "page"), None)
                    if page:
                        break
                except Exception:
                    time.sleep(1)
            if not page:
                raise RuntimeError("无法连接浏览器调试端口")
            self.cdp = CDP(page["webSocketDebuggerUrl"])
            self.cdp.call("Page.enable")
            self.cdp.call("Runtime.enable")
        except Exception:
            self.stop()
            raise

    def stop(self) -> None:
        if self.cdp:
            self.cdp.close()
            self.cdp = None
        proc, self.proc = self.proc, None
        if proc:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
            except Exception:
                pass

    # ---------- 页面操作 ----------
    def _settled(self, ready_js: str | None) -> bool:
        """页面是否真的可用:优先用调用方给的就绪判据,默认等 readyState=complete。"""
        expr = ready_js or "document.readyState === 'complete'"
        return bool(self.cdp.js(expr))

    def navigate(self, url: str, challenge_timeout: float = 60.0,
                 ready_js: str | None = None, settle_timeout: float = 20.0) -> bool:
        """导航到 URL 并等待 Cloudflare 挑战通过 + 页面真正可用。返回是否成功。

        ⚠️ 踩过的坑(赫伯罗特提单号查不出箱号,2026-10-31 实测):
          `document.title` 在 <head> 一解析就变成正式标题,此时 <body>(含 JSF 表单/ViewState)
          还没下载完,`document.readyState` 只是 'interactive'。老版本只等标题,于是:
          回发时 `javax.faces.ViewState` 取到空串 → 服务端返回 HTTP 200 + 一张
          "Error: An unexpected problem occured" 页 → 解析不到箱号 → 误报"查无此单"。
          实测同一单号(HLCUTST260000002):半截页面失败;等表单就绪后成功(2 个箱号)。

        参数:
          ready_js       —— 额外的就绪判据(JS 表达式,取真值即就绪),如"表单里有 ViewState"。
                            给了它就以它为准;超时未满足返回 False(交给调用方重试),不假装成功。
          settle_timeout —— 标题到位后,等页面就绪的最长秒数。
        """
        assert self.cdp
        self.cdp.call("Page.navigate", {"url": url})
        t0 = time.time()
        title_ok_at: float | None = None
        while time.time() - t0 < challenge_timeout + settle_timeout:
            time.sleep(1.0)
            title = str(self.cdp.js("document.title") or "")
            low = title.lower()
            if not (title and "hapag" in low and "请稍候" not in title
                    and "just a moment" not in low and "security" not in low):
                continue
            if title_ok_at is None:
                title_ok_at = time.time()
            if self._settled(ready_js):
                return True
            if time.time() - title_ok_at >= settle_timeout:
                # 标题已到位但页面迟迟不就绪:显式判据未满足 → 让调用方报错重试;
                # 未给判据时保持旧行为(标题到位就算导航成功)。
                return ready_js is None
        return False

    def html(self) -> str:
        assert self.cdp
        return str(self.cdp.js("document.documentElement.outerHTML") or "")

    # ---------- 通用导航(与具体站点无关) ----------
    def goto(self, url: str, ready_timeout: float = 60.0) -> bool:
        """导航到任意 URL,等 document.readyState 变成 complete。返回是否就绪。"""
        assert self.cdp
        self.cdp.call("Page.navigate", {"url": url})
        t0 = time.time()
        while time.time() - t0 < ready_timeout:
            time.sleep(1.5)
            if str(self.cdp.js("document.readyState") or "") == "complete":
                return True
        return False

    def add_init_script(self, source: str) -> None:
        """把 JS 注入到之后每个新文档(用于拦截 XHR/fetch;须在导航前调用)。"""
        assert self.cdp
        self.cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": source})

    def text(self) -> str:
        assert self.cdp
        return str(self.cdp.js("document.body ? document.body.innerText : ''") or "")

    def js(self, expr: str):
        """在页面中执行 JS 表达式并取回值。"""
        assert self.cdp
        return self.cdp.js(expr)

    def dismiss_cookie_banner(self) -> None:
        if not self.cdp:
            return
        self.cdp.js("""(() => {
            ['onetrust-reject-all-handler','onetrust-accept-btn-handler'].forEach(id=>{
                const e=document.getElementById(id); if(e) e.click();
            });
            return 1;
        })()""")
        time.sleep(1.0)

    # ---------- 上下文管理(供适配器 create_session 使用)----------
    def __enter__(self) -> "BrowserBridge":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()


class BrowserSession:
    """适配器用的会话对象。

    既支持 `with adapter.create_session() as s:`(QueryRunner 用法),
    也支持直接调用(如 RouterRunner 只创建、用完 close):首次操作时懒启动浏览器。
    参数直接透传给 BrowserBridge(常用:`no_proxy=True` 让该源的 Chrome 忽略系统代理直连)。
    """

    def __init__(self, **kwargs):
        self._bridge = BrowserBridge(**kwargs)

    @property
    def bridge(self) -> BrowserBridge:
        return self._bridge

    def _ensure(self) -> BrowserBridge:
        if self._bridge.cdp is None:
            self._bridge.start()
        return self._bridge

    # ---- 代理到浏览器桥(懒启动)----
    def navigate(self, url: str, challenge_timeout: float = 60.0,
                 ready_js: str | None = None, settle_timeout: float = 20.0) -> bool:
        return self._ensure().navigate(url, challenge_timeout,
                                       ready_js=ready_js, settle_timeout=settle_timeout)

    def goto(self, url: str, ready_timeout: float = 60.0) -> bool:
        """通用导航(不针对特定站点),等 readyState=complete。"""
        return self._ensure().goto(url, ready_timeout)

    def add_init_script(self, source: str) -> None:
        """注入到之后每个新文档(须在导航前调用)。"""
        self._ensure().add_init_script(source)

    def html(self) -> str:
        return self._ensure().html()

    def text(self) -> str:
        return self._ensure().text()

    def js(self, expr: str):
        return self._ensure().js(expr)

    # ---- 生命周期 ----
    def close(self) -> None:
        self._bridge.stop()

    def __enter__(self) -> "BrowserSession":
        self._ensure()
        return self

    def __exit__(self, *exc) -> None:
        self.close()
