"""达飞轮船 CMA CGM 适配器。

接入方式(2026-09 实测):**混合式 —— 本机 Chrome 打开官网后复用会话,之后纯 HTTP 查询**。

官网 `cma-cgm.com` 的公开追踪页受 Cloudflare + DataDome 保护,纯 HTTP(requests)连首页都是 403。
本适配器不实现验证码识别或绕过,而是通过本机 Chrome 打开追踪页,由网站页面完成校验:
  · 本机 Chrome 访问追踪页 → 页面加载,浏览器会话持有 `datadome` cookie;
  · 把浏览器会话中的 cookie 交给 requests 复用 → 200 且返回结果;不带 cookie → 403;
  · 若中途 403(cookie 过期/轮换),重新打开一次浏览器获取新会话。
所以本适配器采用两步:
  1. `create_session()` 时用浏览器桥访问一次追踪页,把 cookie 种进 requests(每批一次,约 10~15 秒);
  2. 之后每票走**纯 HTTP 表单查询**(约 1 秒/票);若中途 403(cookie 过期/轮换)则重新用浏览器打开官网。

查询接口(从页面表单读得,已实测可用):
    POST https://www.cma-cgm.com/ebusiness/tracking/search
    Content-Type: application/x-www-form-urlencoded
    SearchViewModel.SearchBy=Container          # 官网占位符:"Container Number, Shipment Ref or My Ref"
    SearchViewModel.Reference=<单号>
    SearchViewModel.FromHome=true
    __RequestVerificationToken=<页面隐藏域>(实测不带也能通过,故作为可选)
返回是**服务端渲染的 HTML 结果页**,其中内嵌了完整结构化数据:
    var model = [{ContainerReference, Size, Type, SizeAndType, Vessel, Voyage,
                  EstimatedTimeOfArrival, Location, LocaltionTerminal,
                  ContainerMoveDetails:{
                      containerStatus, references{blReference,shipmentReference,...},
                      routingInformation{portOfLoading,portOfDischarge,vessel,...},
                      pastMoves[], currentMoves[], futureMoves[]   # 完整事件时间线
                  }}]
故解析**不依赖 DOM 结构**,而是直接取这段 JSON,站点改版样式也不影响。

实测样例:`ISB0000000` → 订舱号,2 个箱(FFAU0000001 / GAOU0000001),
伊兹米特(TR) → 上海,中转马耳他,预计到港 2026-09-22 09:00。
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

import requests

from ..browser import BrowserBridge
from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import (
    AdapterError, BaseAdapter, NotFoundError, ParseError, RateLimitError,
    retry_after_seconds,
)

_PAGE = "https://www.cma-cgm.com/ebusiness/tracking"
_API = "https://www.cma-cgm.com/ebusiness/tracking/search"
_PROFILE = Path(__file__).resolve().parent.parent.parent / ".browser_profile_cma"
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36")

_SEP_RE = re.compile(r"[\s\-_.]")
_NOT_FOUND_MARK = "was not found"

# 站点事件码(containerStatus)→ 中文;按子串匹配,容忍大小写与用词变体
_LABEL_MAP = {
    "emptydeliveredtoshipper": "提空箱",
    "emptyreturn": "还空箱",
    "readytobeloaded": "重箱进场(待装船)",
    "loadedonboardxof": "装船(首装港)",
    "loadedonboardtof": "装船(中转港)",
    "loadedonboard": "装船",
    "actualvesseldeparture": "开船",
    "plannedvesseldeparture": "预计开船",
    "actualvesselarrival": "到港",
    "plannedvesselarrival": "预计到港",
    "dischargedintranshipment": "中转卸船",
    "discharged": "卸船",
    "gatein": "重箱进场",
    "gateout": "提箱",
    "delivered": "已交付",
    "receivedforexporttransfer": "出口重箱接收",
    "containerintransitforexport": "出口在途",
    "containerintransit": "在途",
}
# 视为"已到港"的状态(且必须发生在目的港,避免把中转港到港误判成终态)
_ARRIVED_KEYS = ("discharged", "delivered", "emptyreturn")


def _label_cn(status: str) -> str:
    low = (status or "").strip().lower()
    for key, cn in _LABEL_MAP.items():
        if key in low:
            return cn
    return (status or "").strip() or "事件"


def _norm_dt(raw: str) -> str:
    """2026-09-22T09:00:00 → 2026-09-22 09:00;占位时间 0001-01-01 视为空。"""
    s = (raw or "").strip()
    if not s or s.startswith("0001-01-01"):
        return ""
    try:
        return datetime.fromisoformat(s).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return s


class WafBlocked(AdapterError):
    """被 DataDome 拦截,需要重新用浏览器打开官网完成校验。"""

    retryable = False


class CmaCgmAdapter(BaseAdapter):
    key = "cma_cgm"
    display_name = "达飞轮船 CMA CGM"
    id_label = "提单号 / 订舱号 / 箱号 / 参考号"
    home_url = _PAGE
    help_text = (
        "支持 CMA CGM 的**提单号 / 订舱号 / 箱号 / 客户参考号**(如 ISB0000000)。\n"
        "官网有 DataDome 校验:首次查询会**自动打开一次 Chrome 窗口**由页面完成校验(约 10~15 秒),\n"
        "之后同一批次内所有单号走快速通道,无需再开窗。"
    )
    example_id = "ISB0000000"
    request_timeout = 45.0
    uses_browser = True   # 依赖本机浏览器,混合查询时走串行车道

    def __init__(self) -> None:
        self._primed = False

    # ---------------------------------------------------------------- 输入
    def normalize_input(self, raw: str) -> str:
        return _SEP_RE.sub("", (raw or "").strip()).upper()

    # ---------------------------------------------------------------- 会话
    def create_session(self) -> requests.Session:
        """建立 requests 会话;并先用本机浏览器打开官网把会话 cookie 种进来。"""
        s = requests.Session()
        self.apply_proxy_policy(s)
        s.headers.update(self._headers())
        self._prime(s)
        return s

    @staticmethod
    def _headers() -> dict:
        return {
            "User-Agent": _UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Origin": "https://www.cma-cgm.com",
            "Referer": _PAGE,
        }

    def _prime(self, session: requests.Session) -> bool:
        """用浏览器桥访问追踪页,由页面完成校验后把浏览器会话 cookie 复制到 requests。"""
        bridge = BrowserBridge(port=9407, profile_dir=str(_PROFILE), headful=True)
        try:
            bridge.start()
            bridge.goto(_PAGE, ready_timeout=45)
            for _ in range(15):                     # 等 DataDome 挑战跑完
                time.sleep(1.5)
                if "tracking" in str(bridge.cdp.js("document.title") or "").lower():
                    break
            raw = str(bridge.cdp.js("document.cookie") or "")
            n = 0
            for part in raw.split(";"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    session.cookies.set(k.strip(), v.strip(), domain="www.cma-cgm.com")
                    n += 1
            self._primed = n > 0
            return self._primed
        except Exception:                           # noqa: BLE001 - 浏览器不可用时不致命
            self._primed = False
            return False
        finally:
            try:
                bridge.stop()
            except Exception:                       # noqa: BLE001
                pass

    # ---------------------------------------------------------------- 查询
    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not sid:
            raise AdapterError("单号为空")
        html = self._search(session, sid)
        if html is None:                            # 403/cookie 失效 → 重新用浏览器打开官网
            self._prime(session)
            html = self._search(session, sid)
        if html is None:
            raise WafBlocked("被 DataDome 拦截:已尝试重新通过浏览器验证仍失败,请稍后重试")
        return self._parse(html, sid)

    def _search(self, session: requests.Session, sid: str) -> str | None:
        """返回结果页 HTML;被风控(403)时返回 None 交给上层重新过验证。

        429 是**限流**而非验证失效:退避后原样重试,不触发"重开浏览器"这种重型操作。
        """
        data = {
            "SearchViewModel.SearchBy": "Container",
            "SearchViewModel.Reference": sid,
            "SearchViewModel.FromHome": "true",
        }
        try:
            resp = session.post(_API, data=data, timeout=self.request_timeout,
                                allow_redirects=True)
        except requests.RequestException as e:
            raise AdapterError(f"请求 CMA CGM 查询接口失败: {e}") from e
        if resp.status_code == 403:
            return None
        if resp.status_code == 429:
            raise RateLimitError(
                "CMA CGM 接口限流(HTTP 429),将按退避策略延迟重试",
                retry_after=retry_after_seconds(resp),
            )
        if resp.status_code != 200:
            raise AdapterError(f"CMA CGM 查询接口返回 HTTP {resp.status_code}")
        return resp.text
        return None

    # ---------------------------------------------------------------- 解析
    def _parse(self, html: str, sid: str) -> TrackRecord:
        model = self._extract_model(html)
        if not model:
            # 注意:「Your shipment was not found」这句话在成功页里也作为**隐藏模板**存在,
            #      所以只能在内嵌数据为空时才据此判定"未查到"(早期版本踩过这个坑)。
            if _NOT_FOUND_MARK in html.lower():
                raise NotFoundError(f"官网无此单号记录: {sid}")
            raise ParseError("结果页没有内嵌数据(可能未查到,或站点改版)")

        containers: list[ContainerInfo] = []
        events: list[TrackEvent] = []
        vessels: list[str] = []
        arrived = False
        eta = etd = pol = pod = terminal = status_desc = ""
        refs: dict = {}
        pod_arrivals: list[TrackEvent] = []

        for item in model:
            md = item.get("ContainerMoveDetails") or {}
            ri = md.get("routingInformation") or {}
            refs = refs or (md.get("references") or {})
            cnum = str(item.get("ContainerReference") or "").strip()
            if cnum:
                containers.append(ContainerInfo(
                    number=cnum,
                    type_size=self._display_type(html, cnum)
                    or str(item.get("SizeAndType") or "").strip()))
            if not pol:
                pol = str((ri.get("portOfLoading") or {}).get("name") or "").strip()
            if not pod:
                pod = str((ri.get("portOfDischarge") or {}).get("name") or "").strip()
            if not eta:
                eta = _norm_dt(str(item.get("EstimatedTimeOfArrival")
                                   or md.get("estimatedTimeOfArrival") or ""))
            status_desc = status_desc or str(md.get("containerStatus") or "")

            pod_code = str((ri.get("portOfDischarge") or {}).get("code") or "").strip()
            pod_name = str((ri.get("portOfDischarge") or {}).get("name") or "").strip()
            for key in ("pastMoves", "currentMoves", "futureMoves"):
                for mv in (md.get(key) or []):
                    ev = self._to_event(mv)
                    if ev is None:
                        continue
                    ev.reference = f"{cnum} {ev.reference}".strip()   # 标明是哪只箱的动态
                    events.append(ev)
                    st = str(mv.get("containerStatus") or "").lower()
                    planned = st.startswith("planned")       # 计划事件不能当"已到港"依据
                    at_pod = self._at_pod(mv, pod_code, pod_name)
                    if at_pod:
                        # 目的港的"实际"到港/卸船才算终态;计划到港不置 arrived
                        if not planned and (any(k in st for k in _ARRIVED_KEYS)
                                            or "vesselarrival" in st):
                            arrived = True
                        # ETA 兜底收集:计划/实际到港都可用(仍限定在目的港)
                        if "到港" in ev.label:
                            pod_arrivals.append(ev)
                    if not terminal and at_pod:
                        terminal = str(mv.get("locationTerminal") or "").strip()
                    if "actualvesseldeparture" in st and not etd:
                        etd = ev.datetime
                    vv = self._vessel_of(mv)
                    if vv:
                        name = vv.split(" / ")[0]
                        if name not in [x.split(" / ")[0] for x in vessels]:
                            vessels.append(vv)
                        elif key != "futureMoves":   # 同一船:实际航次(过去/当前)覆盖计划航次
                            vessels = [vv if x.split(" / ")[0] == name else x for x in vessels]

        if not containers and not events:
            raise NotFoundError(f"官网无此单号记录: {sid}")
        if not eta and pod_arrivals:
            # 兜底只在**目的港**范围内取:优先"预计到港",其次实际到港。
            # (早期版本只看标签不看港口,会把中转港到港当成目的港 ETA)
            est = next((e for e in pod_arrivals if "预计" in e.label), None)
            eta = (est or pod_arrivals[-1]).datetime
        events = self._dedup(events)
        events.sort(key=lambda e: e.datetime or "9999")

        status = (TrackStatus.OK_ARRIVED if arrived else
                  TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)

        notes = []
        for label, val in (("订舱号", refs.get("shipmentReference")), ("提单号", refs.get("blReference")),
                           ("客户参考", refs.get("customNumber"))):
            if val and str(val).strip() not in ("", "N/A"):
                notes.append(f"{label} {val}")
        if status_desc and status_desc.strip().upper() not in ("N/A", "NONE", "NULL"):
            notes.append(f"当前状态 {_label_cn(status_desc)}")
        if terminal:
            notes.append(f"目的港码头 {terminal}")
        if len(containers) > 1:
            notes.insert(0, f"{len(containers)} 箱")

        return TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=status,
            message=" · ".join(notes),
            vessel_voyage=" → ".join(vessels),
            service="",                         # 该接口未直接给出航线服务代码
            pol=pol,
            etd=etd,
            pod=(f"{pod} / {terminal}" if pod and terminal else pod),
            eta=eta,
            eta_scheduled=not arrived,
            containers=containers,
            events=events,
        )

    # ---- 工具 ----
    @staticmethod
    def _at_pod(mv: dict, pod_code: str, pod_name: str) -> bool:
        """该动态是否发生在**目的港**。

        目的港信息缺失时返回 False —— 宁可不下"已到港"结论,也不能把中转港当成目的港
        (早期版本用 `not pod_code or code == pod_code`,在缺码时会误判已到港)。
        """
        loc = mv.get("location") or {}
        code = str(loc.get("code") or "").strip()
        name = str(loc.get("name") or "").strip()
        if pod_code and code:
            return code == pod_code
        if pod_name and name:
            return pod_name.split("(")[0].strip().upper() in name.upper()
        return False

    @staticmethod
    def _dedup(events: list[TrackEvent]) -> list[TrackEvent]:
        """去掉完全重复的动态(同一只箱的 pastMoves 与 currentMoves 会重复同一条最新事件)。"""
        seen, out = set(), []
        for e in events:
            key = (e.label, e.datetime, e.location, e.reference)
            if key not in seen:
                seen.add(key)
                out.append(e)
        return out

    @staticmethod
    def _extract_model(html: str) -> list:
        """从结果页里取出 `var model = [...]` 这段 JSON(括号配平后 json.loads)。

        页面里可能不止一处 `var model`(埋点/模板里也写过 `var model = []`),
        故逐个候选尝试,取第一个能解析出**非空数组**的;全部失败才算站点改版。
        """
        broken = False
        for m in re.finditer(r"var\s+model\s*=", html):
            arr = CmaCgmAdapter._extract_array(html, m.end())
            if arr is None:                 # 该候选解析失败(多半是诱饵/坏块)
                broken = True
                continue
            if arr:
                return arr
        if broken:
            raise ParseError("结果页内嵌数据解析失败(站点可能改版)")
        return []

    @staticmethod
    def _extract_array(html: str, pos: int):
        """从 pos 之后的第一个 `[` 起做括号配平,返回 list;解析失败返回 None。"""
        start = html.find("[", pos)
        if start < 0:
            return None
        depth, end = 0, None
        for k in range(start, min(len(html), start + 800_000)):
            ch = html[k]
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end = k + 1
                    break
        if end is None:
            return None
        try:
            data = json.loads(html[start:end])
        except ValueError:
            return None
        return data if isinstance(data, list) else None

    @staticmethod
    def _display_type(html: str, cnum: str) -> str:
        """页面里箱型显示为 "45G0 (40HC)",比模型里的 SizeAndType 更直观。

        注意:参考号查询与箱号查询返回的是**两套页面模板**(多结果卡片 vs 单箱详情页),
        所以这里不锚定具体标签,只在箱号附近找形如 (40HC) 的友好箱型;
        取不到时上层会退回模型里的 SizeAndType(如 "45 G0")。
        """
        m = re.search(re.escape(cnum) + r"[\s\S]{0,300}?\((\d{2}[A-Z]{2})\)", html)
        return m.group(1).strip() if m else ""

    @staticmethod
    def _to_event(mv: dict):
        if not isinstance(mv, dict):
            return None
        when = _norm_dt(str(mv.get("containerStatusDate") or ""))
        status = str(mv.get("containerStatus") or "").strip()
        if not (when or status):
            return None
        loc = mv.get("location") or {}
        name = str(loc.get("name") or "").strip()
        term = str(mv.get("locationTerminal") or "").strip()
        where = f"{name} / {term}" if name and term and term not in name else (name or term)
        label = _label_cn(status)
        if status.lower().startswith("planned"):
            label += "·计划"
        vv = CmaCgmAdapter._vessel_of(mv)
        return TrackEvent(label=label, reference=vv, location=where,
                          datetime=when, raw_label=status)

    @staticmethod
    def _vessel_of(mv: dict) -> str:
        name = str(mv.get("vesselName") or "").strip()
        voy = str(mv.get("voyageReference") or "").strip()
        if name and voy:
            return f"{name} / {voy}"
        return name
