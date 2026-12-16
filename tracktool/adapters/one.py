"""海洋网联船务 ONE(Ocean Network Express)适配器。

接入方式(2026-09 实测):**官网公开 JSON 接口,免登录、免 API Key、无需浏览器**。

站点 https://www.one-line.com/one-ecom/manage-shipment/cargo-tracking 是 Next.js SPA,
数据来自 `https://ecomm.one-line.com/api/v2/...`,实测纯 HTTP 可直接调用(前置有 Cloudflare,
但对这些接口不拦截、无验证码)。一次查询调三个接口:

  1) POST /api/v2/edh/containers/track-and-trace/search
       body: {"page":1,"page_length":10,
              "filters":{"search_text":"<单号>","search_type":"BKG_NO"},
              "timestamp":<毫秒>}
       → 命中箱列表:bookingNo / containerNo / containerTypeSize / weight / por / pod / vesselVoyage …
       ⚠ 成功返回 **HTTP 201**(不是 200)
  2) GET  /api/v2/edh/vessel/track-and-trace/voyage-list?booking_no=<订舱号>
       → 分段船名航次:vesselEngName + scheduleVoyageNumber + scheduleDirectionCode,
         pol{locationName,date} / pod{locationName,arrivalDate}(**当地港口时间**)
  3) GET  /api/v2/edh/containers/track-and-trace/cop-events?booking_no=<订舱号>&container_no=<箱号>
       → 完整事件时间线:eventName / triggerType(ACTUAL|ESTIMATED|COASTAL) /
         eventLocalPortDate(**当地港口时间**)/ eventDate(UTC) / location / yard

关于单号格式(ONE 官方规则,页面与前端代码双重印证):
  · 页面提示原文:「Please enter only the last 12 characters of ONE BL number,
    **without the prefix "ONEY"**. Our system does not accept House BL number…」
  · 前端 JS 里就是 `ee = 12, et = "ONEY"` —— 即"取末 12 位、去掉 ONEY 前缀"。
  · `search_type` 的合法取值只有 **CNTR_NO / BKG_NO / PO_NO / ALL**(JS 中 `BL_NO` 出现 0 次),
    所以提单号查询走的是 `BKG_NO`(ONE 把 ONE BL 的后 12 位按订舱号体系检索)。
本适配器据此实现**降级策略**:先用原样单号查,查不到再依次尝试
  ① 原样 + BKG_NO → ② 原样 + CNTR_NO(像箱号时)→ ③ 去掉 ONEY 前缀 → ④ 末 12 位,
命中即用;全部落空才报"未查到"。实测原样与去前缀两种写法服务端都接受,但仍按官方规则保留降级链。
"""
from __future__ import annotations

import re
import time

import requests

from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import (
    AdapterError, AccessDeniedError, BaseAdapter, NotFoundError, ParseError,
    RateLimitError, retry_after_seconds,
)

_API = "https://ecomm.one-line.com/api/v2"
_PAGE = "https://www.one-line.com/one-ecom/manage-shipment/cargo-tracking"
_PREFIX = "ONEY"
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36")

_SEP_RE = re.compile(r"[\s\-_.]")
_CNTR_RE = re.compile(r"^[A-Z]{4}\d{7}$")
_DT_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})")

# 事件名 → 中文(子串匹配,先具体后笼统)
_LABEL_MAP = (
    ("empty container release to shipper", "提空箱(放箱给发货人)"),
    ("gate in to outbound terminal", "出口重箱进场"),
    ("loaded on vessel at port of loading", "装船(装货港)"),
    ("vessel departure from port of loading", "开船(装货港)"),
    ("vessel arrival at t/s port", "到港(中转港)"),
    ("unloaded from vessel at transshipment port", "卸船(中转港)"),
    ("loaded on vessel at transshipment port", "装船(中转港)"),
    ("departure from transshipment port", "开船(中转港)"),
    ("vessel arrival at port of discharge", "到港(卸货港)"),
    ("unloaded from vessel at port of discharg", "卸船(卸货港)"),
    ("gate out from inbound terminal", "进口提箱出场"),
    ("empty container returned", "还空箱"),
    ("container returned", "还空箱"),
)
# 视为"已到港/已交付"的实际事件(子串)
_ARRIVED_KEYS = ("vessel arrival at port of discharge", "unloaded from vessel at port of discharg",
                 "gate out from inbound terminal", "empty container returned",
                 "container returned")


def _norm_dt(raw: str) -> str:
    """'2026-06-28T17:15:00.000Z' → '2026-06-28 17:15'(取墙上时间,不换算时区)。

    注:ONE 的 `eventLocalPortDate` / voyage-list 的 date 是**当地港口时间**,却带了个 Z 后缀,
        这里按墙上时间直接取,不做时区换算 —— 与官网页面显示一致。
    """
    m = _DT_RE.match((raw or "").strip())
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}:{m.group(5)}" if m else ""


def _label_cn(name: str, trigger: str = "") -> str:
    low = (name or "").strip().lower()
    for key, cn in _LABEL_MAP:
        if key in low:
            return cn + ("(预计)" if trigger and trigger.upper() != "ACTUAL" else "")
    return (name or "").strip() or "事件"


class OneAdapter(BaseAdapter):
    key = "one"
    display_name = "海洋网联 ONE(Ocean Network Express)"
    id_label = "提单号 / 订舱号 / 箱号"
    home_url = _PAGE
    help_text = (
        "支持 ONE(海洋网联)的**提单号**(如 ONEYRICGS0000000)、**订舱号**、**箱号**。\n"
        "ONE 官方要求提单号**去掉 ONEY 前缀、只取后 12 位**;本程序会自动处理(含降级重试)。\n"
        "无需登录、无需 Key,查询通常 1~3 秒。"
    )
    example_id = "ONEYRICGS0000000"
    id_pattern_hint = r"^ONEY[A-Z0-9]{6,16}$"
    request_timeout = 45.0
    warmup_url = None                      # 该接口无需预热(实测直接可调)

    # ---------------------------------------------------------------- 会话
    def create_session(self) -> requests.Session:
        """基类 UA 偏旧,这里用新版 Chrome UA(PySide6/Qt 无头环境同样适用)。"""
        s = requests.Session()
        self.apply_proxy_policy(s)
        s.headers.update({
            "User-Agent": _UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Content-Type": "application/json",
            "Origin": "https://www.one-line.com",
            "Referer": _PAGE,
        })
        return s

    # ---------------------------------------------------------------- 输入
    def normalize_input(self, raw: str) -> str:
        return _SEP_RE.sub("", (raw or "").strip()).upper()

    def _candidates(self, sid: str) -> list[tuple[str, str]]:
        """按 ONE 官方规则生成查询候选(原样 → 去 ONEY → 末 12 位),保持顺序去重。"""
        texts: list[str] = [sid]
        if sid.startswith(_PREFIX) and len(sid) > len(_PREFIX):
            texts.append(sid[len(_PREFIX):])
        if len(sid) > 12:
            texts.append(sid[-12:])
        out: list[tuple[str, str]] = []
        for t in texts:
            if not t:
                continue
            for stype in (("BKG_NO", "CNTR_NO") if _CNTR_RE.match(t) else ("BKG_NO",)):
                if (t, stype) not in out:
                    out.append((t, stype))
        return out

    # ---------------------------------------------------------------- 查询
    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not sid:
            raise AdapterError("单号为空")

        rows: list[dict] = []
        used = ""
        for text, stype in self._candidates(sid):
            rows = self._search(session, text, stype)
            if rows:
                used = text
                break
        if not rows:
            raise NotFoundError(f"官网无此单号记录: {sid}(已尝试 {len(self._candidates(sid))} 种写法)")

        booking = str(rows[0].get("bookingNo") or used).strip()
        containers: list[ContainerInfo] = []
        for r in rows:
            num = str(r.get("containerNo") or "").strip()
            if not num:
                continue
            bits = [b for b in (str(r.get("weight") or "").strip(),
                                "SOC" if r.get("socFlag") else "") if b]
            containers.append(ContainerInfo(
                number=num,
                type_size=str(r.get("containerTypeSize") or "").strip(),
                note=" · ".join(bits),
            ))

        legs = self._voyage_list(session, booking)
        events: list[TrackEvent] = []
        if containers:
            events = self._events(session, booking, containers[0].number)

        # 航线终点:优先取"实际到港/交付"事件(计划表只是计划)
        pol, etd = "", ""
        if legs:
            first = legs[0]
            pol = str((first.get("pol") or {}).get("locationName") or "").strip()
            etd = _norm_dt(str((first.get("pol") or {}).get("date") or ""))
        vessels = [f"{l.get('vesselEngName')} / {l.get('scheduleVoyageNumber')}"
                   f"{l.get('scheduleDirectionCode') or ''}".strip() for l in legs]
        vessels = [v for v in vessels if v and not v.startswith("None")]
        pod = str((legs[-1].get("pod") or {}).get("locationName") or "").strip() if legs else ""
        if not pod:
            pod = str((rows[0].get("pod") or {}).get("locationName") or "").strip()

        arrived = any(k in (e.raw_label or "").lower()
                      for e in events if "预计" not in e.label for k in _ARRIVED_KEYS)
        eta = ""
        for e in reversed(events):                       # 实际到港/卸船事件优先
            if "到港(卸货港)" in e.label or "卸船(卸货港)" in e.label:
                if "预计" not in e.label:
                    eta = e.datetime
                    break
        if not eta and legs:                             # 退化:计划表里的预计到港
            eta = _norm_dt(str((legs[-1].get("pod") or {}).get("arrivalDate") or ""))
        if not eta:                                      # 再退化:前往后找预计到港事件
            eta = next((e.datetime for e in events if "到港" in e.label), "")

        status = (TrackStatus.OK_ARRIVED if arrived else
                  TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)

        notes = []
        if len(containers) > 1:
            notes.append(f"{len(containers)} 箱")
        if containers and containers[0].type_size:
            notes.append(f"箱型 {containers[0].type_size}")
        if containers and containers[0].note:
            notes.append(containers[0].note)
        latest = rows[0].get("latestEvent") or {}
        if latest.get("eventName"):
            notes.append(f"最近动态 {_label_cn(str(latest['eventName']))}"
                         f" @ {str(latest.get('locationName') or '').strip()}")
        notes.append("已到港" if arrived else "在途")

        return TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=status,
            message=" · ".join(notes),
            vessel_voyage=" → ".join(vessels),
            service="",                    # 该接口未提供航线服务代码
            pol=pol,
            etd=etd,
            pod=pod,
            eta=eta,
            eta_scheduled=not arrived,
            containers=containers,
            events=sorted(events, key=lambda e: e.datetime or "9999"),
        )

    # ---------------------------------------------------------------- 接口
    def _search(self, session: requests.Session, text: str, stype: str) -> list[dict]:
        body = {"page": 1, "page_length": 10,
                "filters": {"search_text": text, "search_type": stype},
                "timestamp": int(time.time() * 1000)}
        j = self._req(session, "post", f"{_API}/edh/containers/track-and-trace/search", json=body)
        if not isinstance(j, dict):
            return []
        data = j.get("data")
        return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []

    def _voyage_list(self, session: requests.Session, booking: str) -> list[dict]:
        if not booking:
            return []
        j = self._req(session, "get",
                      f"{_API}/edh/vessel/track-and-trace/voyage-list?booking_no={booking}")
        data = (j or {}).get("data") if isinstance(j, dict) else None
        return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []

    def _events(self, session: requests.Session, booking: str, cntr: str) -> list[TrackEvent]:
        if not (booking and cntr):
            return []
        j = self._req(session, "get",
                      f"{_API}/edh/containers/track-and-trace/cop-events"
                      f"?booking_no={booking}&container_no={cntr}")
        data = (j or {}).get("data") if isinstance(j, dict) else None
        out: list[TrackEvent] = []
        for e in (data or []):
            if not isinstance(e, dict):
                continue
            name = str(e.get("eventName") or "").strip()
            when = _norm_dt(str(e.get("eventLocalPortDate") or e.get("eventDate") or ""))
            loc = e.get("location") or {}
            yard = (e.get("yard") or {}).get("yardName") or ""
            where = str(loc.get("locationName") or "").strip()
            if yard and yard.upper() not in where.upper():
                where = f"{where} / {yard}" if where else yard
            out.append(TrackEvent(
                label=_label_cn(name, str(e.get("triggerType") or "")),
                reference=cntr,
                location=where,
                datetime=when,
                raw_label=name,
            ))
        return out

    @staticmethod
    def _req(session: requests.Session, method: str, url: str, **kw):
        try:
            r = session.request(method, url, timeout=45, **kw)
        except requests.RequestException as e:
            raise AdapterError(f"请求 ONE 接口失败: {e}") from e
        if r.status_code not in (200, 201):      # 注意:ONE 成功时返回 201
            if r.status_code == 429:
                raise RateLimitError(
                    "ONE 接口限流(HTTP 429),将按退避策略延迟重试",
                    retry_after=retry_after_seconds(r),
                )
            if r.status_code == 403:
                raise AccessDeniedError("被 ONE 官网访问控制拦截(HTTP 403),本票停止自动重试")
            raise AdapterError(f"ONE 接口返回 HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError as e:
            raise ParseError("ONE 接口未返回 JSON(站点可能改版)") from e
