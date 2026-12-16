"""数据源适配器基类与注册表。

扩展新网站的方法(留好的“接口”):
1. 在 tracktool/adapters/ 下新建一个文件,继承 BaseAdapter,实现:
     - 类属性 key / display_name / id_label / home_url / help_text
     - create_session()(可选覆写)
     - query_one(sid, session) -> TrackRecord
   query_one 内部可自由决定如何请求(支持 GET/POST/JSON API/多步登录),
   但最终必须返回规范化 TrackRecord;异常请抛出 NotFoundError / ParseError / AdapterError。
2. 把适配器类加入 ADAPTER_REGISTRY(在 adapters/__init__.py 中注册)。
3. UI / 导出 / Runner 全部自动生效,无需改动。
"""
from __future__ import annotations

import abc
import os
import time
from contextlib import ExitStack
from typing import Callable, Optional

import requests

from ..cache import RESULT_CACHE
from ..models import TrackRecord, TrackStatus

# ---- 代理策略(按数据源可选)----
# system:使用系统/环境代理(默认;Windows 上 requests 会读注册表里的系统代理)
# direct:忽略一切代理,直连(本机若跑着代理客户端,某些船司域名可能被它挡住/握手失败)
# 覆盖方式(便于用户临时切换,不影响代码默认值):
#   TRACKTOOL_PROXY_MODE=direct|system          全局
#   TRACKTOOL_PROXY_EVERGREEN=system            仅某一个数据源(键名 = 适配器 key 大写)
PROXY_SYSTEM = "system"
PROXY_DIRECT = "direct"
_PROXY_MODES = (PROXY_SYSTEM, PROXY_DIRECT)


def resolve_proxy_mode(key: str, default: str = PROXY_SYSTEM) -> str:
    """按"单源环境变量 > 全局环境变量 > 适配器默认值"解析生效的代理策略。"""
    for env in (f"TRACKTOOL_PROXY_{key.upper()}", "TRACKTOOL_PROXY_MODE"):
        val = (os.environ.get(env) or "").strip().lower()
        if val in _PROXY_MODES:
            return val
    return default


def apply_proxy_mode(session: requests.Session, mode: str) -> None:
    """把代理策略作用到 requests 会话上。

    direct 的正确做法是 `trust_env = False`(忽略环境变量与 Windows 注册表里的系统代理)。
    ⚠️ 踩过的坑:不要用 `session.proxies = {"http": None, "https": None}` ——
    requests 内部 `merge_setting()` 会把**值为 None 的键直接删掉**,等于没设,
    结果系统代理照样生效(实测:请求仍走 127.0.0.1:7897 → 长荣域名握手失败)。
    代价:trust_env=False 也会让 requests 不再读 REQUESTS_CA_BUNDLE/CURL_CA_BUNDLE,
    故这里显式把它们补回来(公司自签 CA 的环境仍可正常校验)。
    """
    if mode != PROXY_DIRECT:
        return
    session.trust_env = False
    session.proxies = {}
    bundle = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE")
    if bundle:
        session.verify = bundle


class AdapterError(Exception):
    """适配器通用异常(网络、站点错误等),默认可按执行器策略重试。"""

    retryable = True


class NotFoundError(AdapterError):
    """站点明确表示该单号不存在。"""

    retryable = False


class ParseError(AdapterError):
    """页面取到但结构无法解析(站点可能改版),原样重试通常无意义。"""

    retryable = False


class AccessDeniedError(AdapterError):
    """访问控制、验证码或凭据失效;继续自动重试可能加重限制。"""

    retryable = False


class RateLimitError(AdapterError):
    """站点限流,可按 Retry-After 或指数退避延迟重试。"""

    def __init__(self, message: str, retry_after: float = 0.0):
        super().__init__(message)
        self.retry_after = max(0.0, retry_after)


def retry_after_seconds(response: requests.Response) -> float:
    """读取数字形式的 Retry-After;非法或未提供时返回 0。"""
    try:
        return max(0.0, float(response.headers.get("Retry-After", "0")))
    except (TypeError, ValueError):
        return 0.0


class BaseAdapter(abc.ABC):
    # ---- 元信息:子类必须填写 ----
    key: str = ""                  # 唯一标识,如 "sinokor"
    display_name: str = ""         # UI 显示名,如 "长锦商船 Sinokor e-Service"
    id_label: str = "单号 / 提单号"
    home_url: str = ""
    help_text: str = ""            # UI 提示(格式要求等)
    id_pattern_hint: str = ""      # 可选: 正则提示,如 "^SNKO\\d{12}$"
    example_id: str = ""

    # ---- 可选凭据(需要 API Key 的数据源填写)----
    requires_key: bool = False
    key_label: str = "API Key"
    key_help: str = ""             # 如何申请 Key 的说明
    api_key: str = ""              # 运行时由 UI / 调用方注入

    def key_valid(self) -> bool:
        return not self.requires_key or bool(self.api_key and self.api_key.strip())

    # ---- 请求行为 ----
    request_timeout: float = 30.0
    warmup_url: Optional[str] = None   # 如需先建会话 cookie,填首页地址
    # 是否依赖本机浏览器(浏览器桥/取 Cookie):此类适配器在混合查询中会被编入
    # 串行车道,避免多个浏览器实例并发互抢;纯 HTTP 适配器可跨船司并行。
    uses_browser: bool = False
    # 代理策略:system(默认) / direct(忽略代理直连,见文件顶部说明)
    proxy_mode: str = PROXY_SYSTEM

    def effective_proxy_mode(self) -> str:
        """生效的代理策略(环境变量可覆盖,见 resolve_proxy_mode)。"""
        return resolve_proxy_mode(self.key, self.proxy_mode)

    def apply_proxy_policy(self, session: requests.Session) -> None:
        """把本数据源的代理策略作用到会话上;自建会话的子类应调用它。"""
        apply_proxy_mode(session, self.effective_proxy_mode())

    def browser_no_proxy(self) -> bool:
        """浏览器桥是否应忽略系统代理(Chrome 加 --no-proxy-server)。"""
        return self.effective_proxy_mode() == PROXY_DIRECT

    # ---- 必须实现 ----
    @abc.abstractmethod
    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        """查询单个单号并返回规范化记录;失败时抛 AdapterError 子类。"""
        raise NotImplementedError

    # ---- 可覆写 ----
    def create_session(self) -> requests.Session:
        """构造带浏览器特征头的会话;子类可按站点要求覆写。"""
        s = requests.Session()
        s.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
            }
        )
        apply_proxy_mode(s, self.effective_proxy_mode())   # 长荣等源可设为 direct
        if self.warmup_url:
            # 部分站点需要先访问一次首页以种下会话 cookie
            try:
                s.get(self.warmup_url, timeout=self.request_timeout)
            except requests.RequestException:
                pass  # 预热失败不致命,交给 query_one 的重试逻辑
        return s

    def normalize_input(self, raw: str) -> str:
        """对输入单号做清洗;返回空串表示非法,由调用方跳过。"""
        return raw.strip().upper()

    def detail_url(self, sid: str) -> str:
        """该单号在官网的核查链接;默认官网首页,支持深链的适配器可覆写。"""
        return self.home_url

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Adapter {self.key}: {self.display_name}>"


def query_with_retry(
    adapter: BaseAdapter,
    sid: str,
    session: requests.Session,
    retries: int,
    retry_delay: float,
    should_stop: Optional[Callable[[], bool]] = None,
) -> TrackRecord:
    """查询单个单号,统一处理重试、查无与结果元数据。"""
    started = time.monotonic()

    def finish(rec: TrackRecord, error_kind: str = "") -> TrackRecord:
        rec.query_duration_ms = int((time.monotonic() - started) * 1000)
        rec.error_kind = error_kind
        return rec

    last_err: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            rec = adapter.query_one(sid, session)
            rec.query_id = sid
            rec.source_key = adapter.key
            rec.source_name = adapter.display_name
            if not rec.detail_url:
                rec.detail_url = adapter.detail_url(sid)
            return finish(rec)
        except NotFoundError as e:
            return finish(TrackRecord(
                query_id=sid, source_key=adapter.key, source_name=adapter.display_name,
                status=TrackStatus.NOT_FOUND, message=str(e),
                detail_url=adapter.detail_url(sid),
            ), type(e).__name__)
        except Exception as e:  # noqa: BLE001 - 单票异常统一转成结果,不拖垮整批
            last_err = e
            if isinstance(e, AdapterError) and not e.retryable:
                break
            if should_stop and should_stop():
                break
            if attempt < retries:
                delay = retry_delay * (2 ** (attempt - 1))
                delay = max(delay, getattr(e, "retry_after", 0.0))
                time.sleep(delay)
    msg = getattr(last_err, "strerror", None) or str(last_err) or type(last_err).__name__
    return finish(TrackRecord(
        query_id=sid, source_key=adapter.key, source_name=adapter.display_name,
        status=TrackStatus.ERROR, message=msg, detail_url=adapter.detail_url(sid),
    ), type(last_err).__name__ if last_err else "")


class QueryRunner:
    """批量执行器:统一负责限速、重试、会话复用与进度回调。"""

    def __init__(
        self,
        adapter: BaseAdapter,
        interval: float = 0.6,     # 相邻请求间隔(秒),避免触发风控
        retries: int = 3,          # 单号失败重试次数
        retry_delay: float = 2.0,
    ):
        self.adapter = adapter
        self.interval = interval
        self.retries = retries
        self.retry_delay = retry_delay
        self._stop = False
        self._last_ts = 0.0

    def request_stop(self) -> None:
        self._stop = True

    def _throttle(self) -> None:
        wait = self.interval - (time.monotonic() - self._last_ts)
        if wait > 0:
            time.sleep(wait)
        self._last_ts = time.monotonic()

    def run(
        self,
        ids: list[str],
        progress: Optional[Callable[[int, int, str], None]] = None,
        on_record: Optional[Callable[[TrackRecord], None]] = None,
        force_refresh: bool = False,
    ) -> list[TrackRecord]:
        """按顺序查询所有单号。progress(index, total, text)。

        成功结果短期复用;force_refresh=True 时跳过缓存读取。单票失败不会中断整批。
        """
        self._stop = False
        results: list[TrackRecord] = []
        total = len(ids)
        with ExitStack() as stack:
            session = None
            for i, sid in enumerate(ids, start=1):
                if self._stop:
                    break
                if progress:
                    progress(i, total, f"查询 {sid} ({i}/{total})")
                record = None if force_refresh else RESULT_CACHE.get(self.adapter.key, sid)
                if record is None:
                    if session is None:
                        session = stack.enter_context(self.adapter.create_session())
                    self._throttle()
                    record = self._query_with_retry(sid, session)
                    RESULT_CACHE.put(self.adapter.key, sid, record)
                results.append(record)
                if on_record:
                    on_record(record)
                if progress:
                    progress(i, total, "完成" if record.status.value != "查询失败" else f"失败: {record.message}")
        return results

    def _query_with_retry(self, sid: str, session: requests.Session) -> TrackRecord:
        return query_with_retry(
            self.adapter, sid, session, self.retries, self.retry_delay,
            should_stop=lambda: self._stop,
        )
