"""按「船名 + 航次」查船期的适配器基类与执行器。

与 adapters/ 下的"按单号查一票货"分开:
  · 输入是 (船名, 航次),不是提单号/箱号;
  · 输出是 VoyageRecord(一条船的挂靠港序列 + 截关时间),不是 TrackRecord。

新增一家船期源 = 新建文件继承 BaseScheduleAdapter,实现 search_vessels / query_voyage,
再在 vessels/__init__.py 的 SCHEDULE_ADAPTERS 注册。
"""
from __future__ import annotations

import abc
import re
import time
from typing import Callable, Optional

import requests

from ..adapters.base import (PROXY_DIRECT, PROXY_SYSTEM, apply_proxy_mode,   # 复用统一的代理策略
                             resolve_proxy_mode)
from ..models import ScheduleStatus, VesselRef, VoyageRecord


class ScheduleError(Exception):
    """船期查询通用异常(网络、站点错误等)。"""


class NoSuchVessel(ScheduleError):
    """按船名/船代码找不到这条船。"""


class NoSuchVoyage(ScheduleError):
    """船存在,但该航次没有船期数据。"""


class BaseScheduleAdapter(abc.ABC):
    # ---- 元信息 ----
    key: str = ""
    display_name: str = ""
    id_label: str = "船名 + 航次"
    home_url: str = ""
    help_text: str = ""
    example_vessel: str = ""
    example_voyage: str = ""            # ⚠️ 航次会随时间前进而过期:示例值只作文档,测试/界面不依赖它
    voyage_hint: str = "可留空"          # 航次输入框的提示(各源航次格式不同)

    request_timeout: float = 30.0
    warmup_url: Optional[str] = None
    uses_browser: bool = False          # True = 依赖本机浏览器桥(界面会提示,补全走缓存)

    # ---- 代理策略(与 adapters/ 同一套语义:环境变量 TRACKTOOL_PROXY_MODE / TRACKTOOL_PROXY_<KEY>)----
    proxy_mode: str = PROXY_SYSTEM

    def effective_proxy_mode(self) -> str:
        return resolve_proxy_mode(self.key, self.proxy_mode)

    def apply_proxy_policy(self, session: requests.Session) -> None:
        apply_proxy_mode(session, self.effective_proxy_mode())

    def browser_no_proxy(self) -> bool:
        """浏览器桥是否加 --no-proxy-server(直连)。"""
        return self.effective_proxy_mode() == PROXY_DIRECT

    # ---- 会话 ----
    def create_session(self) -> requests.Session:
        s = requests.Session()
        s.headers.update({
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36"),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        })
        self.apply_proxy_policy(s)
        if self.warmup_url:
            try:
                s.get(self.warmup_url, timeout=self.request_timeout)
            except requests.RequestException:
                pass
        return s

    # ---- 输入清洗(子类可覆写)----
    def normalize_vessel(self, raw: str) -> str:
        return re.sub(r"\s+", " ", (raw or "").strip()).upper()

    def normalize_voyage(self, raw: str) -> str:
        return re.sub(r"[^0-9A-Za-z]", "", (raw or "").strip()).upper()

    # ---- 必须实现 ----
    @abc.abstractmethod
    def search_vessels(self, text: str, session: requests.Session) -> list[VesselRef]:
        """按船名片段(或代码)搜船,用于界面自动补全。返回空列表表示没搜到。"""

    @abc.abstractmethod
    def query_voyage(self, vessel: str, voyage: str, session: requests.Session) -> VoyageRecord:
        """按船名(或船代码)+ 航次取船期;失败抛 ScheduleError 子类。"""

    # ---- 可覆写 ----
    def suggest(self, text: str) -> list[VesselRef]:
        """供界面"船名自动补全"用。

        默认实现:建会话调 search_vessels。
        ⚠️ 用浏览器桥的适配器**必须覆写**(例如改用本地缓存),否则每次输入都会拉起一个 Chrome。
        """
        if len((text or "").strip()) < 2:
            return []
        try:
            with self.create_session() as session:
                return self.search_vessels(text, session)
        except Exception:                                 # noqa: BLE001 - 补全失败静默
            return []

    def detail_url(self, vessel: str = "", voyage: str = "") -> str:
        return self.home_url

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ScheduleAdapter {self.key}: {self.display_name}>"


class ScheduleRunner:
    """单次船期查询执行器:负责重试与异常兜底(永远返回一条 VoyageRecord)。"""

    def __init__(self, adapter: BaseScheduleAdapter, retries: int = 3, retry_delay: float = 2.0):
        self.adapter = adapter
        self.retries = retries
        self.retry_delay = retry_delay

    def run(self, vessel: str, voyage: str,
            progress: Optional[Callable[[str], None]] = None) -> VoyageRecord:
        last_err: Optional[Exception] = None
        for attempt in range(1, self.retries + 1):
            if progress:
                progress(f"查询 {vessel} / {voyage or '当前航次'}(第 {attempt} 次)")
            try:
                with self.adapter.create_session() as session:
                    rec = self.adapter.query_voyage(vessel, voyage, session)
                rec.source_key = self.adapter.key
                rec.source_name = self.adapter.display_name
                if not rec.detail_url:
                    rec.detail_url = self.adapter.detail_url(vessel, voyage)
                return rec
            except NoSuchVessel as e:
                return self._fail(vessel, voyage, ScheduleStatus.NOT_FOUND, str(e))
            except NoSuchVoyage as e:
                return self._fail(vessel, voyage, ScheduleStatus.NOT_FOUND, str(e))
            except Exception as e:                        # noqa: BLE001 - 兜底
                last_err = e
                if attempt < self.retries:
                    time.sleep(self.retry_delay)
        msg = getattr(last_err, "strerror", None) or str(last_err) or type(last_err).__name__
        return self._fail(vessel, voyage, ScheduleStatus.ERROR, msg)

    def _fail(self, vessel: str, voyage: str, status: ScheduleStatus, msg: str) -> VoyageRecord:
        return VoyageRecord(
            query_vessel=vessel, query_voyage=voyage,
            source_key=self.adapter.key, source_name=self.adapter.display_name,
            status=status, message=msg,
            detail_url=self.adapter.detail_url(vessel, voyage),
        )
