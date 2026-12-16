"""中远海运 COSCO SHIPPING Lines 适配器。

接入方式(2026-09 实测):**官网公开 JSON 接口,免登录、免 API Key**。
站点是 Vue SPA,接口地址写在 `/ebusiness/dist/main.<hash>.js` 里:
    CARGO_TRACKING_SERVICE = https://elines.coscoshipping.com/ebtracking
    /ebtracking/public/bill/<bl>            提单号 → 航段/船名航次/装港/卸港/ETD/ETA
    /ebtracking/public/bill/containers/<bl> 提单号 → 集装箱事件时间线
    /ebtracking/public/containers/<cntr>    箱号   → 该箱的环形状态(circle status)
最小请求要求:仅需一个浏览器 UA(实测无需预热、无需 Referer/webUrl 头、无 WAF 挑战)。

⚠️ 关键格式差异(开发期间实测):
    提单号必须用**站点内部格式 = 去掉字母前缀后的纯数字**。
    "COSU0000000001" 与 "0000000001" 均为脱敏结构示例,不能用于在线查询。
因此 query_one 会先试去前缀形式,再试原样,避免用户直接粘贴带前缀的提单号查不到。

事件语义:`flag` 字段区分实际/计划。实测 "Loaded at First POL" 的 flag=2,
其时间 2026-08-26 08:33 与 actualShipment.actualShippingDate 完全一致 → flag=2 为「实际」,
故 flag=1 时在事件名后标注「·计划」。
"""
from __future__ import annotations

import re

import requests

from ..models import ContainerInfo, ShipmentLeg, TrackEvent, TrackRecord, TrackStatus
from .base import AdapterError, BaseAdapter, NotFoundError, ParseError

_API = "https://elines.coscoshipping.com/ebtracking"
_URL_BILL = _API + "/public/bill/{bl}"
_URL_BILL_CNTRS = _API + "/public/bill/containers/{bl}"
_URL_CNTR = _API + "/public/containers/{cntr}"
_PORTAL = "https://elines.coscoshipping.com/ebusiness/cargoTracking"

# ⚠️ 网宿(WangSu)Bot Guard 按 **UA 版本** 判定(实测对照):
#      Chrome/125 的 UA  → 403 + 响应头 Ws-Action: bot
#      Chrome/152 的 UA  → 200
#   仅换 UA、其余完全相同,故这里必须用较新的 Chrome UA。
#   若哪天开始 403,把下面这行换成当时最新的稳定版即可(见 _UA_FALLBACKS 的自动轮换)。
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36")
# 备用 UA:首个 UA 被风控拦下时自动换下一个重试(应对 UA 版本过期)
_UA_FALLBACKS = (
    _UA,
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36 Edg/152.0.0.0"),
)

_CNTR_RE = re.compile(r"^[A-Z]{4}\d{7}$")          # 箱号:4 字母 + 7 数字
_PREFIX_RE = re.compile(r"^[A-Z]{2,4}(?=\d)")      # 提单号的字母前缀(站点内部只用数字)
_SEP_RE = re.compile(r"[\s\-_.]")

# 站点事件名 → 中文(前缀/子串匹配,容忍站点用词变体;实测出现过的写法都收进来)
_LABEL_MAP = {
    "empty pick up": "提空箱",
    "empty pickup": "提空箱",
    "empty equipment pick": "提空箱",
    "empty equipment return": "还空箱",
    "empty return": "还空箱",
    "empty returned": "还空箱",
    "gate in": "重箱进场",
    "gate-in": "重箱进场",
    "gate out": "提箱",
    "gate-out": "提箱",
    "loaded at first pol": "装船(首装港)",
    "loaded": "装船",
    "on board": "装船",
    "vessel departure": "开船",
    "departure": "开船",
    "vessel arrival": "到港",
    "arrival": "到港",
    "discharged": "卸船",
    "discharge": "卸船",
    "rail": "铁路中转",
    "transship": "中转",
}


def _label_cn(raw: str) -> str:
    low = (raw or "").strip().lower()
    for key, cn in _LABEL_MAP.items():
        if low.startswith(key) or key in low:
            return cn
    return (raw or "").strip() or "事件"


class WafBlocked(AdapterError):
    """被官网风控拦截(网宿 Bot Guard),换 UA / 稍后重试才可能恢复。"""

    retryable = False


class CoscoAdapter(BaseAdapter):
    key = "cosco"
    display_name = "中远海运 COSCO SHIPPING"
    id_label = "提单号 / 订舱号 / 箱号"
    home_url = "https://elines.coscoshipping.com/ebusiness/cargoTracking"
    warmup_url = ""                      # 无需预热:create_session 自带浏览器头即可直连接口
    help_text = (
        "直接粘贴中远海运提单号/订舱号(如 COSU0000000001)或箱号(如 CSNU0000002),无需登录。\n"
        "提单查无时会自动尝试订舱通道;官网内部只用数字,程序会自动去前缀。"
    )
    example_id = "COSU0000000001"
    id_pattern_hint = r"^(?:COSU|COAU)\d{9,12}$"
    request_timeout = 30.0

    def __init__(self) -> None:
        self._ua_index = 0

    # ---------------------------------------------------------------- 会话
    def create_session(self) -> requests.Session:
        """自定义会话:不走 BaseAdapter 的韩语头,改用新版本 Chrome UA(网宿按 UA 版本拦人)。"""
        s = requests.Session()
        self.apply_proxy_policy(s)
        s.headers.update(self._headers(_UA_FALLBACKS[self._ua_index]))
        return s

    @staticmethod
    def _headers(ua: str) -> dict:
        return {
            "User-Agent": ua,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": _PORTAL,
            "Origin": "https://elines.coscoshipping.com",
            "webUrl": "elines",
        }

    # ---------------------------------------------------------------- 输入
    def normalize_input(self, raw: str) -> str:
        """只清掉空格/连字符等分隔符,保留字母前缀(便于表格里显示用户原始单号)。"""
        return _SEP_RE.sub("", (raw or "").strip()).upper()

    @staticmethod
    def _site_form(sid: str) -> str:
        """站点内部提单号格式:去掉字母前缀,只留数字。"""
        return _PREFIX_RE.sub("", sid) or sid

    # ---------------------------------------------------------------- 查询
    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not sid:
            raise AdapterError("单号为空")
        # 被风控拦下时自动换一个 UA 再试(网宿按 UA 版本判定,不是永久封)
        last_err: Exception | None = None
        for _ in range(len(_UA_FALLBACKS)):
            try:
                if _CNTR_RE.match(sid):
                    return self._query_container(session, sid)
                return self._query_bill(session, sid)
            except WafBlocked as e:
                last_err = e
                self._ua_index = (self._ua_index + 1) % len(_UA_FALLBACKS)
                session.headers.update(self._headers(_UA_FALLBACKS[self._ua_index]))
        raise WafBlocked(f"{last_err}(已尝试 {len(_UA_FALLBACKS)} 个 UA,请稍后重试)")

    # ---- 提单号 → 航段 + 事件 ----
    def _query_bill(self, session: requests.Session, sid: str) -> TrackRecord:
        site = self._site_form(sid)
        content = self._get_json(session, _URL_BILL.format(bl=site)) or {}
        is_booking = False
        if not content.get("isbillOfLadingExist"):
            # 提单兜底:站点偶尔也接受带前缀的原样查询。
            if site != sid:
                content = self._get_json(session, _URL_BILL.format(bl=sid)) or {}

        if not content.get("isbillOfLadingExist"):
            # 订舱号与提单号外形相同,但官网使用独立接口。2026-10 用户实测的
            # COSU647…/COAU951… 均在 booking 通道命中,且只接受去前缀数字。
            booking_url = _API + "/public/booking/{no}"
            content = self._get_json(session, booking_url.format(no=site)) or {}
            is_booking = True
            if not (content.get("trackingPath") or content.get("actualShipment")
                    or content.get("actualShipmentPic")):
                raise NotFoundError(f"官网无此提单号/订舱号记录: {sid}")

        legs = [x for x in (content.get("actualShipment") or []) if isinstance(x, dict)]
        if not legs:                                  # 无航段时退用 actualShipmentPic
            legs = [x for x in (content.get("actualShipmentPic") or []) if isinstance(x, dict)]
        if not legs:
            raise ParseError("接口返回了单据信息,但没有航段数据(站点结构可能已改版)")
        first, last = legs[0], legs[-1]               # 中转时 legs 有多段
        path = content.get("trackingPath") or {}

        arrived = bool(last.get("actualArrivalDate"))
        eta = last.get("actualArrivalDate") or last.get("estimatedDateOfArrival") or ""
        status = TrackStatus.OK_ARRIVED if arrived else (
            TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)

        # 提单与订舱使用各自的集装箱事件接口,再加各航段开船/到港事件。
        event_url = ((_API + "/public/booking/containers/{no}") if is_booking
                     else _URL_BILL_CNTRS)
        events, containers = self._fetch_container_events(
            session, site, url_template=event_url)
        events += self._leg_events(legs)
        events.sort(key=lambda e: e.datetime or "9999")   # 按时间排序,中转时间线才读得通
        if not containers:
            containers = [
                ContainerInfo(number=str(c.get("cntrNum") or "").strip())
                for c in (content.get("cargoTrackingContainer") or [])
                if isinstance(c, dict) and c.get("cntrNum")
            ]

        msg_bits = []
        if is_booking:
            msg_bits.append(f"按订舱号查询 {site}")
        if len(legs) > 1:
            msg_bits.append(f"中转 {len(legs)} 程")
        if path.get("currentlyState"):
            msg_bits.append(f"订舱状态 {path['currentlyState']}")
        if path.get("svvd"):
            msg_bits.append(f"航次号 {path['svvd']}")
        if path.get("blType"):
            msg_bits.append(f"{path['blType']} B/L")
        if path.get("cgoAvailTm"):
            msg_bits.append(f"目的港可提货 {path['cgoAvailTm']}")
        if content.get("transportationType3"):
            msg_bits.append(f"内陆运输 {content['transportationType3']}")

        rec = TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=status,
            message=" · ".join(msg_bits),
            # 中转:船名航次按程串联;开船取「第一程离起运港」的时间(否则会误显示成中转港离港时间)
            vessel_voyage=" → ".join(filter(None, (self._vessel_voyage(x) for x in legs))),
            service=str(first.get("service") or last.get("service") or "").strip(),
            receipt=str(path.get("fromCity") or "").strip(),
            pol=str(path.get("pol") or first.get("portOfLoading") or "").strip(),
            etd=str(first.get("actualDepartureDate") or first.get("expectedDateOfDeparture")
                    or first.get("actualShippingDate") or "").strip(),
            pod=str(path.get("pod") or last.get("portOfDischarge") or "").strip(),
            eta=str(eta).strip(),
            delivery=str(path.get("toCity") or "").strip(),
            eta_scheduled=not arrived,
            containers=containers,
            events=events,
            legs=[ShipmentLeg(
                seq=i, vessel_voyage=self._vessel_voyage(x),
                origin=str(x.get("portOfLoading") or "").strip(),
                destination=str(x.get("portOfDischarge") or "").strip(),
                etd=str(x.get("expectedDateOfDeparture") or x.get("actualShippingDate") or "").strip(),
                eta=str(x.get("estimatedDateOfArrival") or "").strip(),
                actual_departure=str(x.get("actualDepartureDate") or "").strip(),
                actual_arrival=str(x.get("actualArrivalDate") or "").strip(),
            ) for i, x in enumerate(legs, 1)],
        )
        return rec

    # ---- 箱号 → 环形状态 ----
    def _query_container(self, session: requests.Session, sid: str) -> TrackRecord:
        content = self._get_json(session, _URL_CNTR.format(cntr=sid)) or {}
        blocks = content.get("containers") or []
        block = next((b for b in blocks if isinstance(b, dict)), None)
        if not block:
            raise NotFoundError(f"官网无此箱号记录: {content.get('notFound') or sid}")

        cntr = block.get("container") or {}
        circles = [c for c in (block.get("containerCircleStatus") or []) if isinstance(c, dict)]
        history = [c for c in (block.get("containerHistorys") or []) if isinstance(c, dict)]
        events = [self._to_event(c, sid) for c in (circles or history)]
        events = [e for e in events if e]

        # 到港判据:环形状态里出现「到港 / 卸船」这类终态词
        arrived = any("arrival" in (e.raw_label or "").lower()
                      or "discharg" in (e.raw_label or "").lower() for e in events)
        eta = ""
        for e in events:
            if "arrival" in (e.raw_label or "").lower():
                eta = e.datetime
        rec = TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=TrackStatus.OK_ARRIVED if arrived else (
                TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL),
            message=(f"{cntr.get('containerType')} · 共 {len(events)} 条箱动态(箱号查询不含船期,建议用提单号)"
                     if cntr.get("containerType") else f"共 {len(events)} 条箱动态"),
            vessel_voyage="",
            service="",
            pol="",
            etd="",
            pod="",
            eta=eta,
            eta_scheduled=not arrived,
            containers=[ContainerInfo(number=str(cntr.get("containerNumber") or sid),
                                      type_size=str(cntr.get("containerType") or ""))],
            events=events,
        )
        return rec

    # ---------------------------------------------------------------- 工具
    @staticmethod
    def _vessel_voyage(leg: dict) -> str:
        name = str(leg.get("vesselName") or "").strip()
        voyage = str(leg.get("voyageNo") or "").strip()
        if name and voyage:
            return f"{name} / {voyage}"
        return name or voyage

    @staticmethod
    def _leg_events(legs: list[dict]) -> list[TrackEvent]:
        """把每个航段的开船/到港变成时间线事件(中转时第 N 程会标注出来)。"""
        multi = len(legs) > 1
        out: list[TrackEvent] = []
        for idx, leg in enumerate(legs, 1):
            tag = f"·第{idx}程" if multi else ""
            vessel = CoscoAdapter._vessel_voyage(leg)
            dep = str(leg.get("actualDepartureDate") or "").strip()
            exp_dep = str(leg.get("expectedDateOfDeparture") or leg.get("actualShippingDate") or "").strip()
            arr = str(leg.get("actualArrivalDate") or "").strip()
            exp_arr = str(leg.get("estimatedDateOfArrival") or "").strip()
            if dep or exp_dep:
                out.append(TrackEvent(
                    label=("开船" if dep else "预计开船") + tag,
                    reference=vessel,
                    location=str(leg.get("portOfLoading") or "").strip(),
                    datetime=dep or exp_dep,
                    raw_label="Actual Departure" if dep else "Estimated Departure",
                ))
            if arr or exp_arr:
                out.append(TrackEvent(
                    label=("到港" if arr else "预计到港") + tag,
                    reference=vessel,
                    location=str(leg.get("portOfDischarge") or "").strip(),
                    datetime=arr or exp_arr,
                    raw_label="Actual Arrival" if arr else "Estimated Arrival",
                ))
        return out

    def _fetch_container_events(self, session: requests.Session, bl: str,
                                url_template: str = _URL_BILL_CNTRS):
        """取提单/订舱下的集装箱事件;失败不致命(航段信息仍然可用)。"""
        try:
            items = self._get_json(session, url_template.format(bl=bl, no=bl))
        except Exception:  # noqa: BLE001
            return [], []
        if not isinstance(items, list):
            return [], []
        events, containers, seen = [], [], set()
        for it in items:
            if not isinstance(it, dict):
                continue
            num = str(it.get("containerNumber") or "").strip()
            if num and num not in seen:
                seen.add(num)
                containers.append(ContainerInfo(number=num,
                                                type_size=str(it.get("containerType") or "").strip()))
            ev = self._to_event(it, num)
            if ev:
                events.append(ev)
        return events, containers

    @staticmethod
    def _to_event(item: dict, reference: str):
        when = str(item.get("locationDateTime") or item.get("timeOfIssue") or "").strip()
        raw = str(item.get("label") or item.get("containerNumberStatus") or "").strip()
        if not (when or raw):
            return None
        label = _label_cn(raw)
        try:                                          # flag=1 → 计划;flag=2 → 实际(实测)
            if int(item.get("flag")) == 1:
                label += "·计划"
        except (TypeError, ValueError):
            pass
        return TrackEvent(
            label=label,
            reference=reference or "",
            location=str(item.get("location") or "").strip(),
            datetime=when,
            raw_label=raw,
        )

    def _get_json(self, session: requests.Session, url: str) -> dict:
        try:
            resp = session.get(url, timeout=self.request_timeout)
        except requests.RequestException as e:
            raise AdapterError(f"请求中远海运官网失败: {e}") from e
        if resp.status_code == 403 or resp.headers.get("Ws-Action", "").lower() == "bot":
            raise WafBlocked(
                "被中远海运官网风控拦截(网宿 Bot Guard,Ws-Action: bot)。"
                "通常是请求过密或 UA 版本过旧;请降低频率后重试"
            )
        if resp.status_code != 200:
            raise AdapterError(f"官网返回 HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as e:
            raise ParseError("官网返回的不是 JSON(可能被风控或站点改版)") from e
        if not isinstance(data, dict):
            raise ParseError("官网返回结构异常")
        code = str(data.get("code") or "")
        if code and code != "200":
            raise AdapterError(f"接口错误 code={code} message={data.get('message')}")
        return (data.get("data") or {}).get("content") if isinstance(data.get("data"), dict) else {}
