"""阳明海运 Yang Ming 货物跟踪适配器(官方网站 JSON 接口)。

提单号规则(官网口径,证据与出处见下,非推测):
  · 完整提单号 = 前缀 **YMJA** + 单号本体(**1 位字母 + 9 位数字**),共 14 位,如 `YMJAN000000000`;
  · 官网多个 B/L 输入框的提示原文:`ex. W123456789 (without prefix "YMJA")`
    —— 即要求填**不带前缀的本体**(10 位);碳排页 B/L 输入框的校验正则就是 `/^[A-Za-z]\\d{9}$/`。
  · 开发期间已验证带前缀与不带前缀两种写法可查询同一票;这里展示的号码均为脱敏测试值。
    服务端不做清洗,带空格的写法会查不到 —— 清洗是前端做的,见本文件 normalize_input。
  · 官网 User Manual(https://e-solution.yangming.com/files/E-Service/UserManual/Tracking_Cargo Tracking.pdf)
    只说明可用 Container No. / B/L No. / Booking No. 三种条件、一次最多 12 个号,**未给出格式规则**。

接口(公开,无需登录/Key,当前无 Akamai 拦截):
GET https://www.yangming.com/api/CargoTracking/GetTracking
    ?paramTrackNo={提单号/订舱号/箱号}&paramTrackPosition=SEARCH&paramRefNo=

返回 JSON:
- successCnt: 命中数(0 = 无此单)
- blList[]: 提单命中的跟踪对象
    basicInfo: 装卸港/船名航次/OB日期/货物概要
    routingInfo.routingSchedule[]: 航程里程碑
        { seq, picQlfr(VESSEL/DESTINATION/…), placeName, dateTime, dateQlfr(Actual/Estimated), berthInfo }
    containerInfo[]: 集装箱列表
"""
from __future__ import annotations

import re

import requests

from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import AdapterError, BaseAdapter, NotFoundError

_API = "https://www.yangming.com/api/CargoTracking/GetTracking"

# 时间格式: "2026/06/30 04:11" 或 "2026/06/30"
_DT_RE = re.compile(r"(\d{4})/(\d{2})/(\d{2})(?:\s+(\d{2}:\d{2}))?")


def _norm_dt(raw: str) -> str:
    if not raw:
        return ""
    raw = raw.strip()
    m = _DT_RE.search(raw)
    if not m:
        return raw
    s = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    if m.group(4):
        s += " " + m.group(4)
    return s


class YangMingAdapter(BaseAdapter):
    key = "yang_ming"
    display_name = "阳明海运 Yang Ming"
    id_label = "提单号 / 订舱号 / 箱号"
    home_url = "https://www.yangming.com/en/esolution/cargo_tracking"
    help_text = (
        "支持提单号、订舱号或箱号查询。\n"
        "提单号按官网口径为「前缀 YMJA + 1 位字母 + 9 位数字」(如 YMJAN000000000);\n"
        "官网也接受不带前缀的本体(如 N000000000),两种写法程序都会原样提交。"
    )
    example_id = "YMJAN000000000"
    # 官网自己的口径:碳排页 B/L 输入框校验 /^[A-Za-z]\d{9}$/,Shipment Management 页提示
    # "ex. W123456789 (without prefix \"YMJA\")" —— 即本体 = 1 位字母 + 9 位数字,前缀 YMJA 可省
    id_pattern_hint = r"^(?:YMJA)?[A-Z]\d{9}$"
    request_timeout = 30.0

    def normalize_input(self, raw: str) -> str:
        """与官网前端一致:去掉非字母数字字符并转大写(官网输入框就是 replace(/[^A-Za-z0-9]/g,""))。"""
        return re.sub(r"[^A-Za-z0-9]", "", (raw or "")).upper()

    def create_session(self) -> requests.Session:
        s = super().create_session()
        s.headers.update(
            {
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Referer": self.home_url,
            }
        )
        return s

    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not re.match(r"^[A-Z0-9]{6,20}$", sid):
            raise AdapterError("单号格式不合法")

        try:
            resp = session.get(
                _API,
                params={
                    "paramTrackNo": sid,
                    "paramTrackPosition": "SEARCH",
                    "paramRefNo": "",
                },
                timeout=self.request_timeout,
            )
        except requests.RequestException as e:
            raise AdapterError(f"网络请求失败: {e}") from e
        if resp.status_code != 200:
            raise AdapterError(f"接口返回 HTTP {resp.status_code}")

        try:
            data = resp.json()
        except ValueError as e:
            raise AdapterError("接口返回非 JSON(可能被风控或改版)") from e

        if data.get("successCnt", 0) == 0:
            raise NotFoundError("该单号在阳明海运无查询结果(或单号不存在)")

        obj = None
        for key in ("blList", "containerList", "bookingList"):
            lst = data.get(key) or []
            if lst:
                obj = lst[0]
                break
        if obj is None:
            raise NotFoundError("该单号无跟踪明细")

        return self._parse(sid, obj)

    # ---- 解析 ----
    def _parse(self, sid: str, obj: dict) -> TrackRecord:
        rec = TrackRecord(query_id=sid, source_key=self.key)
        basic = obj.get("basicInfo") or {}
        routing = obj.get("routingInfo") or {}
        sched = routing.get("routingSchedule") or []

        rec.vessel_voyage = " / ".join(
            x for x in (
                (basic.get("vesselName") or "").strip(),
                (basic.get("voyageCode") or "").strip(),
            ) if x
        ) or ""
        rec.pol = basic.get("loading") or basic.get("receipt") or ""
        rec.pod = basic.get("discharge") or basic.get("delivery") or ""
        if basic.get("obDate"):
            rec.message = f"装船日 {_norm_dt(str(basic['obDate']))}"

        # 航程里程碑 → 事件
        dep_seen = arr_seen = False
        for s in sched:
            if not isinstance(s, dict):
                continue
            pic = s.get("picQlfr") or ""
            place = (s.get("placeName") or "").strip()
            dt_raw = str(s.get("dateTime") or "").strip()
            dt = _norm_dt(dt_raw)
            actual = str(s.get("dateQlfr") or "").lower() == "actual"

            label = {
                "VESSEL": "船舶动态",
                "ORIGIN": "起运港",
                "DESTINATION": "目的港到港",
                "TRANSHIPMENT": "中转港",
                "PORT": "港口动态",
            }.get(pic.upper(), pic or "航程")
            if not actual:
                label += "(预计)"

            ev = TrackEvent(
                label=label,
                reference=rec.vessel_voyage,
                location=place,
                datetime=dt,
                raw_label=f"{pic.upper()}_{s.get('dateQlfr')}",
            )
            rec.events.append(ev)

            if pic.upper() == "VESSEL" and not dep_seen:
                dep_seen = True
                rec.etd = dt
            if pic.upper() == "DESTINATION" and not arr_seen:
                arr_seen = True
                rec.eta = dt
                rec.eta_scheduled = not actual
                rec.status = TrackStatus.OK_ARRIVED if actual else TrackStatus.OK_SCHEDULED

            # 靠泊时间补充
            berth = s.get("berthInfo")
            if berth:
                m = re.search(
                    r"Berthing time at terminal:\s*(\d{4}/\d{2}/\d{2} \d{2}:\d{2})\s*\(([^)]*)\)",
                    str(berth),
                )
                if m:
                    actual2 = m.group(2).strip().lower() == "actual"
                    rec.events.append(
                        TrackEvent(
                            label="码头靠泊" + ("" if actual2 else "(预计)"),
                            reference=rec.vessel_voyage,
                            location=place,
                            datetime=_norm_dt(m.group(1)),
                            raw_label=f"BERTH_{m.group(2).strip()}",
                        )
                    )

        if not arr_seen:
            rec.status = TrackStatus.NO_ARRIVAL
            rec.message = (rec.message + "; " if rec.message else "") + "暂无到港信息"

        # 集装箱
        for c in obj.get("containerInfo") or []:
            if not isinstance(c, dict):
                continue
            note = " / ".join(
                x for x in (
                    f"封号 {c['sealNo']}" if c.get("sealNo") else "",
                    c.get("lastEvent") or "",
                ) if x
            )
            rec.containers.append(
                ContainerInfo(
                    number=str(c.get("ctnrNo") or ""),
                    type_size=f"{c.get('cnSize') or ''}' {c.get('cnType') or ''}".strip(" '"),
                    qty=1,
                    coc_soc="",
                    full_empty="",
                    note=note,
                )
            )
        return rec
