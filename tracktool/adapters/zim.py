"""以星航运 ZIM 适配器 —— 纯 HTTP(官方 API 网关)。

═══════════════════════════════════════════════════════════════════════════
接入方式
  官网追踪页在 Cloudflare 后面,但页面使用的独立 API 网关可直接调用:
      GET https://apigw.zimchina.com/digital/TrackShipment/v2/complete-result
          ?reference={单号}&subscription-key={TRACKTOOL_ZIM_SUBSCRIPTION_KEY}
  订阅键不随仓库分发;使用者需自行从 ZIM 官网当前页面请求中取得,并设置环境变量
  TRACKTOOL_ZIM_SUBSCRIPTION_KEY(也可由调用方通过 adapter.api_key 显式传入)。
  开发期间实测(2026-09-21,直连、不带任何 cookie);下列号码为脱敏测试值:
      · 提单号 ZIMUTST0000001 → 验证 BL JSON 解析(航段/ETA/箱/事件)
      · 箱号   TCLU0000001    → 验证箱号 JSON 解析
      · 不带 subscription-key → 401 Access denied due to missing subscription key
      · 带尾随空格/小写/连字符 → 400(服务端**不做清洗**,由本适配器 normalize)
  ⇒ 所以本数据源**不需要浏览器桥**,与阳明/长锦同档(1 秒级)。
  ⚠️ 若返回 401,请更新环境变量中的订阅键;不要将个人获取的键提交到仓库。

单号形态(页面原文:"Insert B/L, Booking or container number",
          "Please enter up to 10 reference numbers separated by a comma, space or enter.")
  · 提单号:ZIMU + 3 位字母数字 + 7 位数字(14 位),如 ZIMUTST0000001 —— 服务端按此形状识别为 BL
  · 箱号  :ZIMU + 7 位数字(与提单号前缀同形,靠长度区分),如 ZIMU0000002
  · 订舱号:官网声明支持,但**本项目暂无样例实测**(未确认形状)

返回结构(实测):
  consgListItem[]  —— 提单/订舱命中
      blRouteLeg.vpBrl[] : vesselName/voyage/leg/routeCode/portFrom/portTo/
                           depotNameFrom/depotNameTo/sailingDateDt/arrivalDateDt/…
      consDetails.finalEta {etaPodDate, etaDelDate, podInd}   ← 到港 ETA(ETA/ATA 指示)
      consDetails.agreedEta.etaDate                            ← 原始(约定)ETA
      consDetails.podFlag {flag(DELAY/…), prevEta, newEta}      ← 官网自带的 ETA 变更提示
      consDetails.consContainers.consContainersItem[]           ← 箱 + unitActivities 事件
  unitListItem[]   —— 箱号命中(结构同上,少一层 consDetails)
  查无此单:consgListItem[0].referenceType == "ER" 且 consDetails == {}、
            result.returnMessage == "No route legs";
            箱号则是 cycleStatusDesc == "No cycle data found"
═══════════════════════════════════════════════════════════════════════════
"""
from __future__ import annotations

import re
from typing import Optional

import requests

from ..keys import ZIM_KEY_ENV, zim_subscription_key
from ..models import ContainerInfo, ShipmentLeg, TrackEvent, TrackRecord, TrackStatus
from .base import AccessDeniedError, AdapterError, BaseAdapter, NotFoundError, ParseError

_API = "https://apigw.zimchina.com/digital/TrackShipment/v2/complete-result"
_SITE = "https://www.zimchina.com/tools/track-a-shipment"

_SEP_RE = re.compile(r"[\s\-_.]")
_BL14 = re.compile(r"^ZIMU[A-Z0-9]{3}\d{7}$")     # 提单号:ZIMU + 3 位 + 7 位数字
_CNTR11 = re.compile(r"^ZIMU\d{7}$")              # 箱号(同前缀,靠长度区分)
_DT_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})")

# 事件码 → 中文(只收实测见过的码;没见过的直接用官网英文原文,不臆造翻译)
_LABELS = {
    "OCLE": "提空箱(空箱出场)",
    "IEXF": "出口重箱进场",
    "LODF": "装船",
    "CNT_VESSEL_DEPARTURE": "开船",
    "CNT_VESSEL_ARRIVAL": "到港",
    "CNT_VESSEL_DISCHARGE": "卸船",
    "DISCH": "卸船",
}
# 视为"已到港"的指示/事件
_ARRIVED_IND = {"ATA"}
_ARRIVED_CODES = {"CNT_VESSEL_ARRIVAL", "DISCH", "CNT_VESSEL_DISCHARGE"}


def _norm_dt(raw: str) -> str:
    """2026-09-13T21:30:00.000+03:00 → 2026-09-13 21:30(保留站点当地时间)。"""
    if not raw:
        return ""
    m = _DT_RE.search(str(raw))
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}:{m.group(5)}" if m else str(raw).strip()


def _txt(v) -> str:
    return ("" if v is None else str(v)).strip()


class ZimAdapter(BaseAdapter):
    key = "zim"
    display_name = "以星航运 ZIM"
    id_label = "提单号 / 箱号"
    home_url = _SITE
    help_text = (
        "支持 ZIM 提单号(如 ZIMUTST0000001)与箱号(如 ZIMU0000002)。\n"
        "需要先设置环境变量 TRACKTOOL_ZIM_SUBSCRIPTION_KEY(从 ZIM 官网当前页面请求中取得),"
        "无需浏览器、无需登录。"
    )
    example_id = "ZIMUTST0000001"
    id_pattern_hint = r"^ZIMU(?:[A-Z0-9]{3})?\d{7}$"
    request_timeout = 30.0
    uses_browser = False

    # ---------------------------------------------------------------- 输入
    def normalize_input(self, raw: str) -> str:
        """去掉空格/连字符等分隔符并转大写 —— 官网接口对带空格的输入直接返回 400。"""
        return _SEP_RE.sub("", (raw or "").strip()).upper()

    def detail_url(self, sid: str) -> str:
        # 官网深链(实测可直接带参数打开结果页):?consnumber=<单号>
        return f"{_SITE}?consnumber={self.normalize_input(sid)}"

    # ---------------------------------------------------------------- 查询
    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not sid:
            raise AdapterError("单号为空")
        key = zim_subscription_key(self.api_key)
        if not key:
            raise AccessDeniedError(
                "未配置 ZIM subscription-key。请从 ZIM 官网当前页面请求中取得键,"
                f"并设置环境变量 {ZIM_KEY_ENV} 后重试。"
            )
        try:
            resp = session.get(_API, params={"reference": sid, "subscription-key": key},
                               timeout=self.request_timeout)
        except requests.RequestException as e:
            raise AdapterError(f"网络请求失败: {e}") from e

        if resp.status_code == 400:
            raise AdapterError(f"ZIM 接口拒绝该单号(HTTP 400,可能含非法字符): {sid}")
        if resp.status_code == 401:
            raise AdapterError(
                f"ZIM 接口拒绝当前订阅键(HTTP 401):请更新环境变量 {ZIM_KEY_ENV}"
            )
        if resp.status_code != 200:
            raise AdapterError(f"ZIM 接口返回 HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as e:
            raise AdapterError("ZIM 接口返回非 JSON(可能被风控或改版)") from e

        consg = data.get("consgListItem") or []
        unit = data.get("unitListItem") or []

        # ① 提单/订舱命中
        if consg:
            item = consg[0]
            ref_type = _txt(item.get("referenceType"))
            details = item.get("consDetails") or {}
            if ref_type in ("ER",) or not details:
                raise NotFoundError(f"官网无此提单号记录: {sid}({_txt((item.get('result') or {}).get('returnMessage'))})")
            return self._parse(sid, item, details, is_container_query=False)

        # ② 箱号命中
        if unit:
            item = unit[0]
            cycle = _txt(item.get("cycleStatusDesc"))
            if "no cycle data found" in cycle.lower():
                raise NotFoundError(f"官网无此箱号记录: {sid}")
            return self._parse(sid, item, item, is_container_query=True)

        raise NotFoundError(f"官网无此单号记录: {sid}")

    # ---------------------------------------------------------------- 解析
    def _parse(self, sid: str, item: dict, details: dict, is_container_query: bool) -> TrackRecord:
        legs = self._legs(item)
        if not legs:
            msg = _txt(((item.get("result") or {}).get("returnMessage")))
            raise NotFoundError(f"官网无航段信息: {sid}" + (f"({msg})" if msg else ""))

        first, last = legs[0], legs[-1]
        containers = self._containers(details)
        events = self._events(details)

        # ---- 船名航次(多程串起来)----
        chain: list[str] = []
        for lg in legs:
            vv = self._vessel_voyage(lg)
            if vv and vv not in chain:
                chain.append(vv)

        # ---- 到港判定 ----
        final_eta = details.get("finalEta") or item.get("finalEta") or {}
        agreed = details.get("agreedEta") or item.get("agreedEta") or {}
        pod_flag = details.get("podFlag") or item.get("podFlag") or {}
        eta = _norm_dt(_txt(final_eta.get("etaPodDate")) or _txt(last.get("arrivalDateDt")))
        pod_ind = _txt(final_eta.get("podInd") or last.get("arrivalInd")).upper()
        arrived = (pod_ind in _ARRIVED_IND) or any(
            _txt(e.raw_label).upper() in _ARRIVED_CODES for e in events)

        status = (TrackStatus.OK_ARRIVED if arrived else
                  TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)

        # ---- 备注 ----
        notes: list[str] = []
        if is_container_query:
            notes.append("按箱号查询")
        ref_type = _txt(item.get("referenceType"))
        if ref_type and ref_type != "BL":
            notes.append(f"官网单据类型 {ref_type}")
        notes.append("已到港" if arrived else ("在途" if eta else "暂无到港信息"))
        prev, new = _norm_dt(_txt(pod_flag.get("prevEta"))), _norm_dt(_txt(pod_flag.get("newEta")))
        if prev and new and prev != new:
            flag = _txt(pod_flag.get("flag")).upper()
            notes.append(f"ETA {'延误' if flag == 'DELAY' else flag or '变更'}:{prev} → {new}")
        elif agreed.get("etaDate") and eta and _norm_dt(_txt(agreed["etaDate"])) != eta:
            notes.append(f"原定 ETA {_norm_dt(_txt(agreed['etaDate']))}")
        if final_eta.get("etaDelDate"):
            notes.append(f"预计送达 {_norm_dt(_txt(final_eta['etaDelDate']))}")
        if len(containers) > 1:
            notes.append(f"{len(containers)} 箱")
        if details.get("consCycleStatusDesc"):
            notes.append(f"单据状态 {_txt(details['consCycleStatusDesc'])}")

        pol = _txt(details.get("consPolDesc")) or _txt(first.get("portNameFrom"))
        pod = _txt(details.get("consPodDesc")) or _txt(last.get("portNameTo"))
        terminal_from = _txt(first.get("depotNameFrom"))
        terminal_to = _txt(last.get("depotNameTo"))
        if terminal_from:
            pol = f"{pol} / {terminal_from}" if pol else terminal_from
        if terminal_to:
            pod = f"{pod} / {terminal_to}" if pod else terminal_to

        return TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=status,
            message=" · ".join(notes),
            vessel_voyage=" → ".join(chain),
            service=_txt(last.get("routeCode")),      # ZIM 的航线代码(如 SAVSNH2)
            pol=pol,
            pol_code=_txt(first.get("portCodeFrom")),
            pol_terminal=terminal_from,
            etd=_norm_dt(_txt(first.get("sailingDateDt")) or _txt(first.get("berthSailingDate"))),
            pod=pod,
            pod_code=_txt(last.get("portCodeTo")),
            pod_terminal=terminal_to,
            eta=eta,
            eta_scheduled=not arrived,
            containers=containers,
            events=events,
            legs=[ShipmentLeg(
                seq=i, vessel_voyage=self._vessel_voyage(x),
                origin=_txt(x.get("portNameFrom")), origin_code=_txt(x.get("portCodeFrom")),
                origin_terminal=_txt(x.get("depotNameFrom")),
                destination=_txt(x.get("portNameTo")), destination_code=_txt(x.get("portCodeTo")),
                destination_terminal=_txt(x.get("depotNameTo")),
                etd=_norm_dt(_txt(x.get("sailingDateDt"))),
                eta=_norm_dt(_txt(x.get("arrivalDateDt"))),
                actual_departure=(_norm_dt(_txt(x.get("sailingDateDt")))
                                 if _txt(x.get("sailingInd")).upper() in {"ATD", "ACTUAL", "A"} else ""),
                actual_arrival=(_norm_dt(_txt(x.get("arrivalDateDt")))
                               if _txt(x.get("arrivalInd")).upper() in _ARRIVED_IND else ""),
            ) for i, x in enumerate(legs, 1)],
        )

    # ---- 小工具 ----
    @staticmethod
    def _legs(item: dict) -> list[dict]:
        """兼容两种结构:提单的 blRouteLeg.vpBrl[] 与箱号的 vpBrl.vpBrl[]。"""
        for path in (("blRouteLeg", "vpBrl"), ("vpBrl", "vpBrl")):
            node: object = item
            for key in path:
                node = (node or {}).get(key) if isinstance(node, dict) else None
            if isinstance(node, list) and node:
                return [x for x in node if isinstance(x, dict)]
        vp = item.get("vpBrl")
        if isinstance(vp, list):
            return [x for x in vp if isinstance(x, dict)]
        return []

    @staticmethod
    def _vessel_voyage(leg: dict) -> str:
        name = _txt(leg.get("vesselName"))
        voy = _txt(leg.get("voyage")) + _txt(leg.get("leg"))
        return f"{name} / {voy}" if name and voy else (name or voy)

    def _containers(self, details: dict) -> list[ContainerInfo]:
        out: list[ContainerInfo] = []
        node = details.get("consContainers") or {}
        for c in (node.get("consContainersItem") or []):
            if not isinstance(c, dict):
                continue
            num = f"{_txt(c.get('unitPrefix'))}{_txt(c.get('unitNo')).replace(' ', '')}"
            note = " · ".join(x for x in (_txt(c.get("cycleStatusDesc")),
                                          f"箱型 {_txt(c.get('cargoType'))}" if c.get("cargoType") else "")
                              if x)
            out.append(ContainerInfo(number=num, type_size=_txt(c.get("cargoType")), qty=1, note=note))
        # 箱号查询时,箱信息挂在 item 自身
        if not out and details.get("unitPrefix"):
            num = f"{_txt(details.get('unitPrefix'))}{_txt(details.get('unitNo')).replace(' ', '')}"
            out.append(ContainerInfo(number=num, type_size=_txt(details.get("cargoType")), qty=1,
                                     note=_txt(details.get("cycleStatusDesc"))))
        return out

    def _events(self, details: dict) -> list[TrackEvent]:
        acts: list[dict] = []
        node = details.get("consContainers") or {}
        for c in (node.get("consContainersItem") or []):
            acts += ((c.get("unitActivities") or {}).get("unitActivitiesItem") or [])
        if not acts:                                    # 箱号查询:事件在 item 上
            acts = ((details.get("unitActivities") or {}).get("unitActivitiesItem") or [])

        out: list[TrackEvent] = []
        seen: set[tuple] = set()
        for a in acts:
            if not isinstance(a, dict):
                continue
            code = _txt(a.get("activityCode"))
            dt = _norm_dt(_txt(a.get("activityDateTz")))
            place = _txt(a.get("placeFromDesc")) or _txt(a.get("placeFrom"))
            key = (code, dt, place)
            if key in seen:
                continue
            seen.add(key)
            desc = _txt(a.get("activityDesc"))
            out.append(TrackEvent(
                label=_LABELS.get(code.upper(), desc or code or "事件"),
                reference="",
                location=place,
                datetime=dt,
                raw_label=code,
            ))
        out.sort(key=lambda e: e.datetime or "9999")
        return out


# ------------------------------------------------------------------ 备注
# 未确认项(不做推测):
#   · 订舱号查询:官网页面声明支持("Insert B/L, Booking or container number"),
#     但本项目**没有订舱号样例**,未实测其形状与返回(referenceType 预期为 BK/BKG)。
#   · 提单号前缀 ZIMU 之后的 3 位含义未确认;脱敏样例 ZIMUTST0000001 只用于测试号码形状。
#   · 是否存在 ZIMU 之外的提单前缀:未确认(路由规则按实测的 ZIMU 形状写)。
#   · 箱号前缀:实测 ZIM 自有箱用 ZIMU;租箱(如本票的 TCLU0000001)不在识别表内,
#     与马士基/赫伯罗特同样的取舍 —— 租箱公司代码无法判断承运人,需手动选源。
