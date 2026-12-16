"""以星航运 ZIM 船期适配器 —— 按「船名 + 航次」查挂靠港与 ETA(纯 HTTP)。

═══════════════════════════════════════════════════════════════════════════
背景:zimchina.com 的 tracking 接口响应里带 `scheduleByVesselUrl`,顺着找到船期页
  /schedules/schedule-by-vessel。网站本身在 Cloudflare 后面,但**船期接口在独立的 API 网关**,
  与 tracking 一样可纯 HTTP 直连(实测 2026-09-21)。

两步链路(均需官网前端 subscription-key,由使用者通过环境变量
TRACKTOOL_ZIM_SUBSCRIPTION_KEY 提供):
  ① 船名 → 船代码
     GET https://apigw.zimchina.com/digitalMasterData/Vessels/v1
          ?searchTerm=ZIM OPAL&subscription-key=<TRACKTOOL_ZIM_SUBSCRIPTION_KEY>
     → {"count":1,"results":[{"vesselCode":"ZO4","vesselName":"ZIM Opal"}]}
     · 也支持精确代码查询:?code=ZO4(值须匹配 ^[A-Z0-9]{2,10}$,小写/带空格会 400)
  ② (船代码, 航次) → 挂靠港表
     GET https://apigw.zimchina.com/digitalSchedules/Vessels/v2/{vesselCode}/result
          ?voyageNo=<整数>&subscription-key=<TRACKTOOL_ZIM_SUBSCRIPTION_KEY>
     → vesselName/vesselCode/lloyd(IMO)/lineCode(航线)/availableVoyageNumbers/items[]
       items[] 每个挂靠港含:portName/portCode/depotName(码头)/
                            arrivalDate/departDate/docClosingDate/
                            containerClosingDate/vgmClosingDate/firstGateInDate

实测要点(决定实现方式):
  · `voyageNo` **必须能解析成整数**:传 "11W"/"12E" → HTTP 400
    "Parameter 'voyageNo' value could not be parsed as type 'Integer'";
  · `voyageNo` **可省略** → 返回当前航次(实测省略时 currentVoyageNo=11、voyageNo=None);
  · `countryCode` 可省略(带 CN 与不带结果一致;填 ZZ 会略有差异,故默认不传,可用环境变量覆盖);
  · 查无航次/查无船代码 → HTTP 200 但体积极小、vesselName=None、items 为空 ⇒ 判"未查到该航次";
  · 交叉验证:ZIM OPAL / 航次 12 的 SHANGHAI 到港 2026-09-13 21:30,与提单号
    ZIMUTST0000001 的 tracking 结果(Current ETA 2026-09-13 21:30)**完全一致**。
═══════════════════════════════════════════════════════════════════════════
"""
from __future__ import annotations

import os
import re

import requests

from ..keys import ZIM_KEY_ENV, zim_subscription_key
from ..models import PortCall, ScheduleStatus, VesselRef, VoyageRecord
from .base import BaseScheduleAdapter, NoSuchVessel, NoSuchVoyage, ScheduleError

_ROOT = "https://apigw.zimchina.com"
_SEARCH = f"{_ROOT}/digitalMasterData/Vessels/v1"
_SCHEDULE = f"{_ROOT}/digitalSchedules/Vessels/v2/{{code}}/result"
_PAGE = "https://www.zimchina.com/schedules/schedule-by-vessel"

_CODE_RE = re.compile(r"^[A-Z0-9]{2,10}$")     # 服务端对 code 的约束(原样搬来)
_DT_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})")


def _norm_dt(raw) -> str:
    """2026-09-13T21:30:00+08:00 → 2026-09-13 21:30(保留站点当地时间,不做时区换算)。"""
    if not raw:
        return ""
    m = _DT_RE.search(str(raw))
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}:{m.group(5)}" if m else str(raw).strip()


class ZimScheduleAdapter(BaseScheduleAdapter):
    key = "zim"
    display_name = "以星航运 ZIM 船期"
    home_url = _PAGE
    help_text = (
        "按「船名 + 航次」查挂靠港与到港/离港时间(数据源:ZIM 官网船期)。\n"
        "船名支持模糊搜索(如 ZIM OPAL,也可直接填船代码 ZO4);航次填整数(如 12),留空则查当前航次。\n"
        "接口为官网公开 API,无需登录、无需浏览器。"
        "需要先设置环境变量 TRACKTOOL_ZIM_SUBSCRIPTION_KEY(从 ZIM 官网当前页面请求中取得)。"
    )
    example_vessel = "ZIM OPAL"
    example_voyage = ""                 # ⚠️ 航次(11/12/13…)会随时间前进:留空=当前航次,永远可用
    voyage_hint = "整数,如 12;留空=当前航次"

    # ---------------------------------------------------------------- 选船
    def search_vessels(self, text: str, session: requests.Session) -> list[VesselRef]:
        q = (text or "").strip()
        if not q:
            return []
        # 像船代码就直接按代码精确查(服务端对 code 有正则约束,不合格就别发)
        if _CODE_RE.match(q.upper()) and not re.search(r"\s", q):
            try:
                hit = self._get(session, _SEARCH, {"code": q.upper()})
                out = self._vessels(hit)
                if out:
                    return out
            except ScheduleError:
                pass
        hit = self._get(session, _SEARCH, {"searchTerm": q})
        return self._vessels(hit)

    def resolve_vessel(self, vessel: str, session: requests.Session) -> VesselRef:
        """把用户输入(船名或船代码)解析成 (船名, 船代码)。"""
        v = self.normalize_vessel(vessel)
        if not v:
            raise NoSuchVessel("船名不能为空")
        candidates = self.search_vessels(v, session)
        if not candidates:
            raise NoSuchVessel(f"没有找到名为「{vessel}」的船(ZIM 船期库)")
        for c in candidates:                              # 优先完全同名
            if c.name.upper() == v or c.code.upper() == v:
                return c
        return candidates[0]

    @staticmethod
    def _vessels(payload: dict) -> list[VesselRef]:
        return [VesselRef(code=str(x.get("vesselCode") or "").strip(),
                          name=str(x.get("vesselName") or "").strip())
                for x in (payload.get("results") or []) if isinstance(x, dict)]

    # ---------------------------------------------------------------- 查船期
    def query_voyage(self, vessel: str, voyage: str, session: requests.Session) -> VoyageRecord:
        # 先把航次校验掉(非法输入不必联网,也避免"网络抖动"掩盖格式错误)
        voy = self.normalize_voyage(voyage)
        params: dict[str, str] = {}
        if voy:
            if not voy.isdigit():
                raise ScheduleError(
                    f"ZIM 船期的航次号必须是整数(收到「{voyage}」);"
                    f"可用航次见结果表,示例 {self.example_vessel} / {self.example_voyage}")
            params["voyageNo"] = voy
        country = (os.environ.get("TRACKTOOL_ZIM_COUNTRY") or "").strip()
        if country:
            params["countryCode"] = country.upper()

        ref = self.resolve_vessel(vessel, session)
        data = self._get(session, _SCHEDULE.format(code=ref.code), params)
        return self.parse_voyage(vessel, voyage, ref, data)

    # ---------------------------------------------------------------- 解析
    def parse_voyage(self, vessel: str, voyage: str, ref: VesselRef, data: dict) -> VoyageRecord:
        """把船期接口响应解析成 VoyageRecord(纯函数,便于离线回归测试)。"""
        items = [x for x in (data.get("items") or []) if isinstance(x, dict)]
        name = (data.get("vesselName") or "").strip()
        # 顺序很重要:查无航次时官网同样返回 isSuccess=false + message="common.Error",
        # 所以先按"没有挂靠港 / 没有船名"判「未查到该航次」,之后才轮到真正的接口错误。
        if not items or not name:
            raise NoSuchVoyage(
                f"{ref} 在航次「{voyage or '当前'}」下没有船期数据"
                f"(可查航次:{', '.join(str(x) for x in (data.get('availableVoyageNumbers') or [])) or '无'})")
        if data.get("isSuccess") is False:
            raise ScheduleError(str(data.get("message") or "接口返回 isSuccess=false"))

        voy = self.normalize_voyage(voyage)
        code = (data.get("vesselCode") or ref.code or "").strip()
        current_voy = str(data.get("currentVoyageNo") or "").strip()
        voy_no = str(data.get("voyageNo") or voy or current_voy).strip()
        rec = VoyageRecord(
            query_vessel=self.normalize_vessel(vessel),
            query_voyage=voyage,
            status=ScheduleStatus.OK,
            vessel_name=name,
            vessel_code=code,
            imo=str(data.get("lloyd") or "").strip(),
            call_sign=str(data.get("call") or "").strip(),
            flag=str(data.get("flag") or "").strip(),
            built=str(data.get("built") or "").strip(),
            service=" / ".join(x for x in (str(data.get("lineCode") or "").strip(),
                                           str(data.get("lineName") or "").strip()) if x),
            voyage_no=voy_no,
            current_voyage=current_voy,
            direction=str(data.get("direction") or "").strip(),
            next_voyage=str(data.get("nextVoyage") or "").strip(),
            previous_voyage=str(data.get("previousVoyage") or "").strip(),
            available_voyages=[str(x) for x in (data.get("availableVoyageNumbers") or [])],
            detail_url=self.detail_url(code, voy_no),
        )
        for i, it in enumerate(items, start=1):
            rec.port_calls.append(PortCall(
                seq=i,
                port_name=str(it.get("portName") or "").strip(),
                port_code=str(it.get("portCode") or "").strip(),
                terminal=str(it.get("depotName") or "").strip(),
                arrival=_norm_dt(it.get("arrivalDate")),
                berth=_norm_dt(it.get("berthArrivalDate")),
                departure=_norm_dt(it.get("departDate")),
                doc_closing=_norm_dt(it.get("docClosingDate")),
                container_closing=_norm_dt(it.get("containerClosingDate")),
                vgm_closing=_norm_dt(it.get("vgmClosingDate")),
                first_gate_in=_norm_dt(it.get("firstGateInDate")),
                voyage_no=str(it.get("voyageNum") or "").strip(),
                direction=str(it.get("direction") or "").strip(),
            ))
        rec.message = self._message(rec)      # 必须在填完挂靠港之后再算(要报数量/首末港)
        return rec

    @staticmethod
    def _message(rec: VoyageRecord) -> str:
        bits = []
        # 用户没填航次 → 说明取的是当前航次(注意 voyage_no 已被回填,不能用它判断)
        if not (rec.query_voyage or "").strip() and rec.current_voyage:
            bits.append(f"未指定航次,已取当前航次 {rec.current_voyage}")
        if rec.available_voyages:
            bits.append("可查航次 " + "/".join(rec.available_voyages))
        bits.append(f"挂靠港 {len(rec.port_calls)} 个")
        if rec.port_calls:
            first, last = rec.port_calls[0], rec.port_calls[-1]
            if first.arrival:
                bits.append(f"首港 {first.port_name} {first.arrival}")
            if last.arrival:
                bits.append(f"末港 {last.port_name} {last.arrival}")
        return " · ".join(bits)

    def detail_url(self, vessel: str = "", voyage: str = "") -> str:
        v = (vessel or "").strip()
        w = self.normalize_voyage(voyage)
        if v and w:
            return f"{_PAGE}?vesselcode={v}&voyageno={w}"
        return _PAGE

    # ---------------------------------------------------------------- HTTP
    @staticmethod
    def _get(session: requests.Session, url: str, params: dict) -> dict:
        p = dict(params)
        key = zim_subscription_key()
        if not key:
            raise ScheduleError(
                "未配置 ZIM subscription-key。请从 ZIM 官网当前页面请求中取得键,"
                f"并设置环境变量 {ZIM_KEY_ENV} 后重试。"
            )
        p["subscription-key"] = key
        try:
            resp = session.get(url, params=p, timeout=30,
                               headers={"Referer": _PAGE, "Origin": "https://www.zimchina.com"})
        except requests.RequestException as e:
            raise ScheduleError(f"网络请求失败: {e}") from e
        if resp.status_code == 401:
            raise ScheduleError(
                f"ZIM 船期接口拒绝当前订阅键(HTTP 401):请更新环境变量 {ZIM_KEY_ENV}")
        if resp.status_code == 400:
            raise ScheduleError(f"ZIM 船期接口拒绝该请求(HTTP 400):{resp.text[:160]}")
        if resp.status_code != 200:
            raise ScheduleError(f"ZIM 船期接口返回 HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as e:
            raise ScheduleError("ZIM 船期接口返回非 JSON(可能被风控或改版)") from e
        # 注意:isSuccess=false 不在这里判 —— 查无航次时也会返回 false+common.Error,
        # 由 query_voyage 先按"有无挂靠港"区分"未查到"与"真错误"。
        return data if isinstance(data, dict) else {}


# ------------------------------------------------------------------ 备注
# 未确认项(不推测):
#   · 船名搜索是前缀/片段匹配(实测 "ZIM O" 能出结果),但匹配规则(是否含别名、是否区分大小写)
#     官网未公开 —— 适配器策略是:优先完全同名,否则取第一条;
#   · `countryCode` 的作用未确认(带 CN 与不带结果一致,填 ZZ 略有差异),故默认不传,
#     需要时用环境变量 TRACKTOOL_ZIM_COUNTRY 覆盖;
#   · 航次号在 ZIM 是整数,但别家船司的航次形态不同(如 2620S / 11W) —— 归一化留给各适配器自己实现。
