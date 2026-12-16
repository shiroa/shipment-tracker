"""东方海外 OOCL 适配器(CargoSmart 官方 Cargo Tracking API,需 API Key)。

════════════════════════════════════════════════════════════════════════════
为什么这个适配器默认【不启用】(2026-09 实测结论)
════════════════════════════════════════════════════════════════════════════
OOCL 官网的公开货物追踪**已经无法用程序抓取**:

1. 旧入口已下线。`pbservice.moc.oocl.com/party/cargotracking/cargo_tracking_search.jsf`
   页面里直接写着 "The previous tracking page has been discontinued."
2. 现入口 = 新版「控制塔」(Control Tower):
   `https://www.oocl.com/Pages/ExpressLink.aspx?eltype=ct&businessType=blNumber&businessNumber=<单号>&language=zh`
   → 302 跳到 `pbcontroltower.digital.oocl.com/scct/public/moc/cargoTracking?...`
   (顺带一提:该页面有 cookie 同意闸门,`CookieModeSwitches()==='no'` 时会直接屏蔽查询,
    需先种 `AcceptCookie` cookie。)
3. 真正取数的接口 `POST /scct/scct_customer/public/moc-cargo-tracking/summary`
   **服务端强制要求人机验证令牌**,实测(带 ExpressLink 下发的合法 ticket):
       403 {"code":"403","message":"captchaToken is required"}
   令牌来自 **CargoSmart 滑块验证码**(`cs-captcha-beta-public.cargosmart.com`,
   `captchaType=slideRotation`)。同族的 `/public/cargoTracking/*` 接口虽不校验验证码,
   但响应经 `decryptData()` 加密,且需要从 summary 拿到的内部 shipment 标识,实测均返回 500。
   ⇒ 换言之:**没有 Key 就只能靠"解验证码",本项目不做这件事**(属于绕过站点防护)。

官方合规通路(本文件实现的就是它):
    CargoSmart *Cargo Tracking API Specification v1.1*(OOCL 追踪的后端就是 CargoSmart)
        GET {host}/openapi/cargoes/tracking
            ?appKey=<你的 appKey>&scacCode=OOLU
            &billOfLadingNumber=<提单号> | &bookingNumber=<订舱号> | &cntrNumber=<箱号>
    规范文档: https://www.cargosmart.com/requestForm_cson/pdf/CargoSmart_API_Specification_for_Cargo_Tracking_V1.1.pdf
    appKey 需向 CargoSmart 申请;申请后会分配**专属域名**(规范里写作 https://xxxxx.bigschedules.com),
    因此 host 可配置:默认 `_DEFAULT_HOST`,或用环境变量 `TRACKTOOL_CARGOSMART_HOST` 覆盖。

启用方式(拿到 appKey 后):
    1. 在 `tracktool/adapters/__init__.py` 里取消 oocl 的注释;
    2. (可选)在 `tracktool/router.py` 的 _BL_RULES 里加 `re.compile(r"^OOLU\\d{9,12}$"), "oocl"`
       以及箱主映射 "OOLU": "oocl";
    3. 启动程序 → 数据源选「东方海外 OOCL」→ 在 API Key 输入框粘贴 appKey。

⚠️ 诚实声明:本适配器是**按官方规范文档实现**的,但**未经真实 Key 联调**——
   字段映射依据规范第 5 页起给出的响应样例与字段表;若实际返回与规范有出入,
   请把原始响应存下来再校正 `_parse_shipment()`。
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime

import requests

from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import AdapterError, BaseAdapter, NotFoundError, ParseError

_DEFAULT_HOST = "https://api.cargosmart.com"      # 实际以 CargoSmart 分配的专属域名为准
_ENV_HOST = "TRACKTOOL_CARGOSMART_HOST"
_SCAC = "OOLU"                                     # 东方海外 SCAC 代码

_CNTR_RE = re.compile(r"^[A-Z]{4}\d{6,7}$")

# CargoSmart 标准事件码 → 中文(规范里 CSEventCode 是标准码,CarrierEventCode 是船司码)
_EVENT_CN = {
    "empty_pickup": "提空箱",
    "empty_return": "还空箱",
    "gate_in": "重箱进场",
    "gate_out": "出场",
    "loaded": "装船",
    "loaded_on_vessel": "装船",
    "vessel_departure": "开船",
    "vessel_arrival": "到港",
    "discharged": "卸船",
    "discharged_from_vessel": "卸船",
    "carrier_rel": "船司放货",
    "customs_release": "海关放行",
    "rail_departure": "铁路发车",
    "rail_arrival": "铁路到达",
    "delivered": "已交付",
}


def _label_cn(code: str, fallback: str = "") -> str:
    key = (code or "").strip().lower()
    if key in _EVENT_CN:
        return _EVENT_CN[key]
    for k, v in _EVENT_CN.items():
        if k in key or key in k:
            return v
    return (fallback or code or "事件").strip()


def _loc_dt(dt_obj) -> tuple[str, str]:
    """从 CargoSmart 的 Java Date 结构里取【当地墙上时间】与区名。

    规范样例: locDT = {"CSTimeZone":"PST","_value":{"year":116,"month":11,"date":12,
                     "hours":20,"minutes":9,"seconds":42,"timeInMillis":1481573382000}}
    year/month 是 Java 约定(year-1900、month 从 0 开始)。
    退化路径:没有 locDT 时用 GMT.timeInMillis(绝对时间,按 UTC 输出)。
    """
    if not isinstance(dt_obj, dict):
        return "", ""
    zone = str(dt_obj.get("CSTimeZone") or dt_obj.get("timeZone") or "").strip()
    val = dt_obj.get("_value") if isinstance(dt_obj.get("_value"), dict) else None
    if val is None and isinstance(dt_obj.get("GMT"), dict):
        val = dt_obj["GMT"]
    if isinstance(val, dict) and val.get("year") is not None:
        try:
            t = datetime(int(val["year"]) + 1900, int(val.get("month", 0)) + 1, int(val.get("date", 1)),
                         int(val.get("hours") or 0), int(val.get("minutes") or 0))
            return t.strftime("%Y-%m-%d %H:%M"), zone
        except (TypeError, ValueError):
            pass
    ms = None
    if isinstance(val, dict):
        ms = val.get("timeInMillis")
    if ms is None and isinstance(dt_obj.get("GMT"), dict):
        ms = dt_obj["GMT"].get("timeInMillis")
    if ms:
        try:
            return datetime.utcfromtimestamp(int(ms) / 1000).strftime("%Y-%m-%d %H:%M"), "UTC"
        except (TypeError, ValueError, OSError):
            pass
    return "", zone


def _place(node) -> str:
    """把 {facility:{facilityName},port:{portName,city,state,country}} 拼成可读地点。"""
    if not isinstance(node, dict):
        return ""
    fac = (node.get("facility") or {}).get("facilityName") or ""
    port = node.get("port") or {}
    pname = port.get("portName") or port.get("city") or ""
    tail = ", ".join(x for x in (port.get("state"), port.get("country")) if x)
    parts = [p for p in (pname, fac) if p]
    return "-".join(parts) + (f"({tail})" if tail else "")


class OoclAdapter(BaseAdapter):
    key = "oocl"
    display_name = "东方海外 OOCL(CargoSmart 官方 API)"
    id_label = "提单号 / 订舱号 / 箱号"
    home_url = "https://www.oocl.com/schi/ourservices/eservices/cargotracking/Pages/cargotracking.aspx"
    help_text = (
        "本数据源走 CargoSmart 官方 Cargo Tracking API,**需要 appKey**。\n"
        "支持 提单号(如 OOLU0000000000)/ 订舱号 / 箱号。\n"
        "appKey 向 CargoSmart 申请;若你的接口域名不是默认值,请设环境变量 "
        f"{_ENV_HOST}。\n"
        "注:官网公开页面已由「控制塔 + 滑块验证码」保护,无法免 Key 抓取。"
    )
    example_id = "OOLU0000000000"
    id_pattern_hint = r"^OOLU\d{9,12}$"

    requires_key = True
    key_label = "CargoSmart appKey"
    key_help = ("向 CargoSmart 申请 Cargo Tracking API 的 appKey(规范:CargoSmart API Specification "
                "for Cargo Tracking v1.1)。申请后会分配专属域名,形如 https://xxxxx.bigschedules.com;"
                f"若与默认域名不同,请另设环境变量 {_ENV_HOST}=https://xxxxx.bigschedules.com")

    request_timeout = 45.0

    # ---------------------------------------------------------------- 查询
    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not sid:
            raise AdapterError("单号为空")
        if not (self.api_key or "").strip():
            raise AdapterError(
                "缺少 CargoSmart appKey:请先在左侧填写(获取方式见下方说明)"
            )
        host = (os.environ.get(_ENV_HOST) or _DEFAULT_HOST).rstrip("/")
        params = {"appKey": self.api_key.strip(), "scacCode": _SCAC}
        if _CNTR_RE.match(sid):
            params["cntrNumber"] = sid
        elif re.match(r"^OOLU\d+$", sid):
            params["billOfLadingNumber"] = sid
        else:
            params["bookingNumber"] = sid          # 非 OOLU 前缀的按订舱号尝试

        url = f"{host}/openapi/cargoes/tracking"
        try:
            resp = session.get(url, params=params, timeout=self.request_timeout)
        except requests.RequestException as e:
            raise AdapterError(f"请求 CargoSmart 接口失败: {e}") from e
        if resp.status_code in (401, 403):
            raise AdapterError(f"appKey 无效或无权限(HTTP {resp.status_code})")
        if resp.status_code != 200:
            raise AdapterError(f"CargoSmart 接口返回 HTTP {resp.status_code}")
        try:
            payload = resp.json()
        except ValueError as e:
            raise ParseError("CargoSmart 接口未返回 JSON(请核对域名是否正确)") from e
        return self._parse_shipment(payload, sid)

    # ---------------------------------------------------------------- 解析
    def _parse_shipment(self, payload: dict, sid: str) -> TrackRecord:
        errors = payload.get("errors") or []
        if errors:
            msg = "; ".join(str(e.get("message") or e) if isinstance(e, dict) else str(e)
                            for e in errors)
            if any(k in msg.lower() for k in ("not found", "no record", "no data", "invalid b/l")):
                raise NotFoundError(f"CargoSmart 无此单号记录: {sid} ({msg})")
            raise AdapterError(f"CargoSmart 返回错误: {msg}")

        content = payload.get("shipmentContent")
        if isinstance(content, str):                   # 规范:shipmentContent 是内嵌 JSON 字符串
            try:
                content = json.loads(content)
            except ValueError as e:
                raise ParseError("shipmentContent 不是合法 JSON") from e
        if not isinstance(content, dict):
            raise ParseError("响应缺少 shipmentContent(或结构已变更)")

        for err in (content.get("queryError") or []):
            msg = str(err.get("message") if isinstance(err, dict) else err)
            if any(k in msg.lower() for k in ("not found", "no record", "no data")):
                raise NotFoundError(f"CargoSmart 无此单号记录: {sid}")
            if msg:
                raise AdapterError(f"CargoSmart 查询错误: {msg}")

        blsvvd = content.get("BLSVVD") or {}
        vessel = str(blsvvd.get("vesselName") or "").strip()
        voyage = str(blsvvd.get("voyage") or "").strip()
        vessel_voyage = f"{vessel} / {voyage}" if vessel and voyage else (vessel or voyage)

        pods = content.get("containerDetail") or []
        containers, events = [], []
        arrived = False
        eta = etd = ""
        for item in pods:
            if not isinstance(item, dict):
                continue
            cn = item.get("containerNumber") or {}
            if isinstance(cn, dict) and cn.get("containerNumber"):
                num = str(cn["containerNumber"]).strip()
                if cn.get("containerCheckDigit"):
                    num += str(cn["containerCheckDigit"]).strip()
                size = (str(cn.get("CSContainerSizeType") or "").strip()
                        or str(cn.get("carrCntrSizeType") or "").strip())
                if num not in [c.number for c in containers]:
                    containers.append(ContainerInfo(number=num, type_size=size))
            for ev in (item.get("event") or []):
                if not isinstance(ev, dict):
                    continue
                parsed = self._to_event(ev)
                if parsed:
                    events.append(parsed)
        events.sort(key=lambda e: e.datetime or "9999")

        # 航段/首末港:优先 shipmentLeg,退化到 POL/POD/firstPOL/lastPOD
        legs = [x for x in (content.get("shipmentLeg") or []) if isinstance(x, dict)]
        first_leg = legs[0] if legs else content
        last_leg = legs[-1] if legs else content
        pol = _place(first_leg.get("POL") or content.get("POL") or content.get("firstPOL"))
        pod = _place(last_leg.get("POD") or content.get("POD") or content.get("lastPOD"))

        # 到港/开船:优先航段级 DT 字段,退化到事件
        for key in ("arrivalDT", "actualArrivalDT", "estimatedArrivalDT"):
            for v in (last_leg.get(key) or []):
                t, zone = _loc_dt(v)
                if t:
                    eta = t + (f" {zone}" if zone and zone != "UTC" else "")
                    arrived = arrived or ("actual" in key or key == "arrivalDT")
                    break
            if eta:
                break
        for key in ("departureDT", "actualDepartureDT", "estimatedDepartureDT"):
            for v in (first_leg.get(key) or []):
                t, zone = _loc_dt(v)
                if t:
                    etd = t + (f" {zone}" if zone and zone != "UTC" else "")
                    break
            if etd:
                break

        # 事件兜底:从事件里取开船/到港(并判定实际或预计)
        for e in events:
            low = (e.raw_label or "").lower()
            if not etd and ("departure" in low or "loaded" in low):
                etd = e.datetime
            if "arrival" in low or "discharged" in low:
                eta = eta or e.datetime
                if "(实际)" in e.label or e.raw_label.lower().startswith("a"):
                    arrived = True
        if not arrived and eta:
            for e in events:
                if "到港" in e.label and "(预计)" not in e.label:
                    arrived = True
                    break

        status = (TrackStatus.OK_ARRIVED if arrived else
                  TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)

        summary = content.get("shipmentSummary") or {}
        status_bits = [f"{s.get('description', '').strip()}{s.get('status', '')}".strip()
                       for s in (summary.get("status") or []) if isinstance(s, dict)]
        msg_bits = []
        if blsvvd.get("service"):
            msg_bits.append(f"航线 {blsvvd['service']}")
        if content.get("bookingNumber"):
            msg_bits.append("订舱号 " + ",".join(map(str, content["bookingNumber"])))
        msg_bits += [b for b in status_bits if b]

        return TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=status,
            message=" · ".join(msg_bits),
            vessel_voyage=vessel_voyage,
            service=str(blsvvd.get("service") or "").strip(),
            pol=pol,
            etd=etd,
            pod=pod,
            eta=eta,
            eta_scheduled=not arrived,
            containers=containers,
            events=events,
        )

    @staticmethod
    def _to_event(ev: dict):
        cs = ev.get("CSEvent") or {}
        code = str(cs.get("CSEventCode") or "").strip()
        desc = str(cs.get("EventDescription") or "").strip()
        ind = str(cs.get("EstActIndicator") or "").strip().upper()   # A=Actual, E=Estimated
        when, zone = _loc_dt(ev.get("eventDT") or {})
        loc_node = ev.get("Location") or {}
        loc = str(loc_node.get("LocationName") or "").strip()
        city = (loc_node.get("CityDetails") or {}).get("City") if isinstance(loc_node.get("CityDetails"), dict) else ""
        if city and city not in loc:
            loc = f"{loc},{city}" if loc else str(city)
        if not (code or desc or when):
            return None
        label = _label_cn(code, desc)
        if ind == "E":
            label += "(预计)"
        elif ind == "A":
            label += "(实际)"
        if zone and zone.upper() != "UTC":
            label += f"[{zone}]"
        return TrackEvent(
            label=label,
            reference="",
            location=loc,
            datetime=when,
            raw_label=f"{ind or ''}{code}",
        )
