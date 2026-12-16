"""赫伯罗特 Hapag-Lloyd 官方 API 适配器(推荐通道)。

背景:
- 官网 www.hapag-lloyd.com/.cn 整站有 Akamai Bot Manager,网页直抓不可行(HTTP 403);
- Hapag-Lloyd 提供官方自助 API 门户 https://api-portal.hlag.com/ —— 免费注册、订阅
  "Shipment Tracking" 类 API 后获得 API Key,即可按提单号/订舱号/箱号查询运输事件
  (DCSA 行业标准,含预计到港 EST / 实际到港 ACT 时间)。

端点与鉴权:
- 门户订阅后给出的实际 API host 与 header 名以门户文档为准;
  本适配器将常用默认值集中放在类常量,拿到正式 Key 后如不符,仅需修改下方常量即可。
"""
from __future__ import annotations

import json
import re

import requests

from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import AdapterError, BaseAdapter, NotFoundError, ParseError

# ---------- 端点/鉴权配置(以 api-portal.hlag.com 订阅文档为准可调整) ----------
API_BASE = "https://api.hlag.com"
EVENTS_PATH = "/shipment-tracking/v3/events"
# 鉴权 header 候选:Azure APIM 常见 Ocp-Apim-Subscription-Key,亦有 x-api-key
AUTH_HEADERS = ("Ocp-Apim-Subscription-Key", "x-api-key", "X-API-Key")

_ISO_TS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")

# DCSA eventTypeCode → 展示名
_EVENT_LABELS = {
    "ARRI": "到港",
    "DEPA": "开船",
    "GATE": "闸口操作",
    "RAMP": "坡道操作",
    "LOAD": "装船",
    "DISC": "卸船",
    "STRT": "起运",
    "CMPL": "完成",
    "CUS": "海关放行",
    "CUST": "清关完成",
    "HOLD": "扣留",
    "RELS": "放行",
    "REQU": "要求",
    "RCFM": "确认",
    "REJE": "拒绝",
    "RSTR": "限制",
    "OSRC": "运输开始",
    "OSAR": "运输到达",
    "VEDG": "船舶离港",
    "VACG": "船舶到港",
}


def _fmt_iso(ts: str) -> str:
    m = _ISO_TS.search(ts or "")
    return m.group(0).replace("T", " ") if m else (ts or "").strip()


class HapagLloydApiAdapter(BaseAdapter):
    key = "hapag_lloyd_api"
    display_name = "赫伯罗特 Hapag-Lloyd(官方 API)"
    id_label = "提单号 / 订舱号 / 箱号"
    home_url = "https://api-portal.hlag.com/"
    help_text = (
        "需先在官方门户 api-portal.hlag.com 免费注册并订阅跟踪 API,"
        "把获得的 API Key 填入下方;然后粘贴提单号(如 HLCUTST260000003)查询。"
    )
    key_help = "注册地址: https://api-portal.hlag.com/ (免费,需公司邮箱)"
    example_id = "HLCUTST260000003"

    requires_key = True
    request_timeout = 30.0

    # ---- 实现 ----
    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        if not self.key_valid():
            raise AdapterError("缺少 API Key:请先在界面填写(注册 api-portal.hlag.com 获取)")

        sid = sid.strip().upper()
        if not re.match(r"^[A-Z0-9]{6,25}$", sid):
            raise AdapterError("单号格式不合法")

        last_err: Exception | None = None
        # 依次尝试候选鉴权 header(正式 Key 通常只需其中一个)
        for header_name in AUTH_HEADERS:
            try:
                headers = {header_name: self.api_key.strip()}
                resp = session.get(
                    API_BASE + EVENTS_PATH,
                    params={"blNumber": sid},
                    headers=headers,
                    timeout=self.request_timeout,
                )
            except requests.RequestException as e:
                last_err = e
                continue

            if resp.status_code in (200, 206):
                return self._parse_json(sid, resp.json())
            if resp.status_code in (401, 403):
                raise AdapterError(
                    f"API 鉴权失败(HTTP {resp.status_code}):请检查 API Key 是否正确、"
                    f"是否已订阅该 API 且网络可达(host={API_BASE})"
                )
            if resp.status_code in (404, 204):
                # 尝试以订舱号/箱号作为备选参数再查一次
                try:
                    resp2 = session.get(
                        API_BASE + EVENTS_PATH,
                        params={"carrierBookingReference": sid},
                        headers={header_name: self.api_key.strip()},
                        timeout=self.request_timeout,
                    )
                    if resp2.status_code == 200:
                        return self._parse_json(sid, resp2.json())
                except requests.RequestException:
                    pass
                raise NotFoundError("该单号在 Hapag-Lloyd 无跟踪事件(或单号不存在)")
            last_err = AdapterError(f"API 返回 HTTP {resp.status_code}")

        if isinstance(last_err, AdapterError):
            raise last_err
        raise AdapterError(f"网络请求失败: {last_err}")

    # ---- 解析(DCSA 事件结构)----
    def _parse_json(self, sid: str, data) -> TrackRecord:
        rec = TrackRecord(query_id=sid, source_key=self.key)

        # 兼容两种返回:顶层 events 数组,或包裹在 shipments/… 内 —— 递归收集事件
        events = self._collect_events(data)
        if not events:
            raise NotFoundError("该单号在 Hapag-Lloyd 无跟踪事件(或单号不存在)")

        evs: list[TrackEvent] = []
        containers_seen: set[str] = set()
        dep_est = dep_act = arr_est = arr_act = None
        dep_loc = arr_loc = ""

        for e in events:
            code = str(e.get("eventTypeCode") or e.get("shipmentEventTypeCode") or "")
            code = code.upper()
            classifier = str(e.get("eventClassifierCode") or "").upper()
            dt_raw = e.get("eventDateTime") or e.get("eventCreatedDateTime") or ""
            dt = _fmt_iso(dt_raw)
            loc = self._loc_name(e.get("location") or {})
            # 船名/航次
            tc = e.get("transportCall") or {}
            vessel = (tc.get("vesselName") or "").strip()
            voyage = (tc.get("carrierVoyageNumber") or "").strip()
            ref = f"{vessel} / {voyage}" if (vessel or voyage) else (e.get("equipmentReference") or "")

            label_code = code.split("_")[0]
            label = _EVENT_LABELS.get(label_code, code)
            if classifier == "EST":
                label += "(预计)"
            elif classifier == "ACT":
                label += "(实际)"

            evs.append(TrackEvent(label=label, reference=ref, location=loc,
                                  datetime=dt, raw_label=f"{code}_{classifier}"))

            if label_code == "DEPA":
                dep_loc = dep_loc or loc
                if classifier == "ACT" and not dep_act:
                    dep_act = dt
                elif classifier == "EST" and not dep_est:
                    dep_est = dt
            elif label_code == "ARRI":
                arr_loc = arr_loc or loc
                if classifier == "ACT" and not arr_act:
                    arr_act = dt
                elif classifier == "EST" and not arr_est:
                    arr_est = dt

            eq = (e.get("equipmentReference") or "").strip()
            if eq and eq not in containers_seen:
                containers_seen.add(eq)
                rec.containers.append(ContainerInfo(number=eq))

        # 汇总到统一字段
        if dep_act or dep_est:
            rec.vessel_voyage = next((x.reference for x in evs if x.raw_label.startswith("DEPA")), "")
            rec.pol = dep_loc
            rec.etd = dep_act or dep_est
        if arr_act or arr_est:
            if not rec.vessel_voyage:
                rec.vessel_voyage = next((x.reference for x in evs if x.raw_label.startswith("ARRI")), "")
            rec.pod = arr_loc
            rec.eta = arr_act or arr_est
            rec.eta_scheduled = bool(arr_est and not arr_act)
            rec.status = TrackStatus.OK_ARRIVED if arr_act else TrackStatus.OK_SCHEDULED
        else:
            rec.status = TrackStatus.NO_ARRIVAL
            rec.message = "已有运输事件但暂无到港记录"
        rec.events = evs
        return rec

    @staticmethod
    def _collect_events(node) -> list[dict]:
        """递归收集所有含 eventTypeCode 的事件对象。"""
        out: list[dict] = []
        if isinstance(node, dict):
            if node.get("eventTypeCode") or node.get("shipmentEventTypeCode"):
                out.append(node)
            else:
                for v in node.values():
                    out.extend(HapagLloydApiAdapter._collect_events(v))
        elif isinstance(node, list):
            for v in node:
                out.extend(HapagLloydApiAdapter._collect_events(v))
        return out

    @staticmethod
    def _loc_name(loc) -> str:
        if not isinstance(loc, dict):
            return ""
        parts = []
        if loc.get("locationName"):
            parts.append(str(loc["locationName"]))
        if loc.get("UNLocationCode"):
            parts.append(f"({loc['UNLocationCode']})")
        elif loc.get("locationCode"):
            parts.append(f"({loc['locationCode']})")
        if loc.get("address"):
            addr = loc["address"]
            if isinstance(addr, dict) and addr.get("addressName"):
                parts.insert(0, str(addr["addressName"]))
        return " ".join(parts)
