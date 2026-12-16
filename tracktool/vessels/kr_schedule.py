"""长锦商船 / 兴亚海运 船期适配器 —— 两家共用同一套 e-Service 平台(纯 HTTP)。

═══════════════════════════════════════════════════════════════════════════
平台(ebiz.sinokor.co.kr 与 ebiz.heungaline.com 完全同构):
  · 菜单:/Schedule/VesselSchedule(按船)、/Schedule/PortSchedule(按港)、/Schedule/TerminalInfo
  · 船名自动补全:POST /Schedule/GetVslList  data={"Prefix": "<≥3 字符>"}
        → [{"Text":"[QDVY] QINGDAO VOYAGER","Value":"QDVY", ...}, …]
        (页面 JS 的 select 回调就是从 Text 的 "[ ]" 里截船代码赋给隐藏域 vsl)
  · 船期查询:GET /Schedule/VesselSchedule?vsl=<船代码>&yyyymm=<YYYYMM>
        → 服务端渲染 <table id="tblList"><tbody id="tblListBody"> 数据行
        列:Vessel / Voyage | Port | Wharf | Arrival | Day | Berth | Day | Departure | Day | Remark
  · 匿名可用(AuthStr 字段空着也能查),无验证码、无 Akamai/Cloudflare;
    两家只差域名 —— 故本文件用一个基类 + 两个子类(与 adapters/ 下 sinokor/heung_a 的分法一致)。

实测(2026-09-25,纯 HTTP):
  · 长锦:Prefix="QINGDA" → 补全里有 [QDVY] QINGDAO VOYAGER;
          vsl=QDVY&yyyymm=202609 → 16 行,含
          "QINGDAO VOYAGER / 2606N | SHANGHAI, CHINA | WAIGAOQIAO PIER #5 |
           到 2026-09-07 18:30 | 靠泊 2026-09-14 14:00 | 离 2026-09-15 13:00"
  · 兴亚:vsl=LCVY&yyyymm=202609 → 18 行(LAEM CHABANG VOYAGER / 2605E、2605W、2606N …)
  · **交叉验证**:提单 SNKO000000000001 的 tracking 给 "QINGDAO VOYAGER / 2606N"、
    ETA 2026-09-14 14:00 —— 与船期表里 SHANGHAI 的**靠泊(Berth)时间**完全一致。

注意:`yyyymm` 不是严格"只返回该月",而是返回该船**围绕该月**的船期(实测 202609 也带出 7-8 月的
2605E/2606N),所以同一个月的响应里常含多个航次 ⇒ 用户给了航次就按行过滤,没给就整月列出。
═══════════════════════════════════════════════════════════════════════════
"""
from __future__ import annotations

import json
import re
from datetime import date

import requests

from ..models import PortCall, ScheduleStatus, VesselRef, VoyageRecord
from .base import BaseScheduleAdapter, NoSuchVessel, NoSuchVoyage, ScheduleError

_TAG_RE = re.compile(r"<[^>]+>")
_ITEM_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(.*)$")     # "[QDVY] QINGDAO VOYAGER"


def _cell(html: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", html)).strip()


class _KrEbizScheduleAdapter(BaseScheduleAdapter):
    """长锦/兴亚 e-Service 船期的共用实现,子类只给 key/域名/文案。"""

    base_url: str = ""                 # 子类填,如 https://ebiz.sinokor.co.kr
    example_vessel = "QINGDAO VOYAGER"
    example_voyage = ""                # ⚠️ 航次(2606N…)按月前进:留空=列出该船全部航次,永远可用
    voyage_hint = "如 2606N;留空=全部航次"

    # ---- 会话 ----
    def create_session(self) -> requests.Session:
        s = requests.Session()
        s.headers.update({
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36"),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,zh-CN;q=0.7",
            "X-Requested-With": "XMLHttpRequest",
        })
        self.apply_proxy_policy(s)
        try:                           # 先访问一次船期页,拿会话 cookie(平台惯例)
            s.get(f"{self.base_url}/Schedule/VesselSchedule", timeout=self.request_timeout)
        except requests.RequestException:
            pass
        return s

    # ---- 选船 ----
    def search_vessels(self, text: str, session: requests.Session) -> list[VesselRef]:
        q = re.sub(r"\s+", " ", (text or "").strip())
        if len(q) < 3:                 # 平台的 autocomplete 就是 minLength: 3
            return []
        try:
            resp = session.post(f"{self.base_url}/Schedule/GetVslList",
                                data={"Prefix": q}, timeout=self.request_timeout)
        except requests.RequestException as e:
            raise ScheduleError(f"网络请求失败: {e}") from e
        if resp.status_code != 200:
            raise ScheduleError(f"船名联想接口返回 HTTP {resp.status_code}")
        return self.parse_vsl_list(resp.text)

    @staticmethod
    def parse_vsl_list(payload: str) -> list[VesselRef]:
        """解析 /Schedule/GetVslList 的返回(纯函数,便于离线回归)。"""
        try:
            items = json.loads(payload)
        except ValueError:
            return []
        out: list[VesselRef] = []
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict):
                continue
            m = _ITEM_RE.match(str(it.get("Text") or ""))
            if m:
                out.append(VesselRef(code=m.group(1).strip(), name=m.group(2).strip()))
            elif it.get("Value"):
                out.append(VesselRef(code=str(it["Value"]).strip(), name=str(it.get("Text") or "").strip()))
        return out

    def resolve_vessel(self, vessel: str, session: requests.Session) -> VesselRef:
        v = self.normalize_vessel(vessel)
        if len(v) < 3:
            raise NoSuchVessel("船名至少输入 3 个字符(该平台补全接口要求)")
        cands = self.search_vessels(v, session)
        if not cands:
            raise NoSuchVessel(f"没有找到名为「{vessel}」的船({self.display_name} 船期库)")
        for c in cands:                # 完全同名优先
            if c.name.upper() == v or c.code.upper() == v:
                return c
        return cands[0]

    # ---- 查船期 ----
    def query_voyage(self, vessel: str, voyage: str, session: requests.Session) -> VoyageRecord:
        voy = self.normalize_voyage(voyage)
        ref = self.resolve_vessel(vessel, session)

        today = date.today()
        months = [f"{today.year}{today.month:02d}",
                  f"{(today.year + (today.month // 12))}{today.month % 12 + 1:02d}"]
        rows: list[list[str]] = []
        used_month = ""
        for month in months:
            rows = self._fetch_rows(session, ref.code, month)
            used_month = month
            if rows and (not voy or any(self._row_voyage(r) == voy for r in rows)):
                break                  # 命中(或用户没指定航次)就够
        if not rows:
            raise NoSuchVoyage(f"{ref} 在 {months[0]} 及之后没有船期数据")
        return self.build_record(vessel, voyage, ref, rows, used_month)

    def build_record(self, vessel: str, voyage: str, ref: VesselRef,
                     rows: list[list[str]], used_month: str) -> VoyageRecord:
        """把船期页解析出的行整理成 VoyageRecord(纯函数,便于离线回归)。"""
        voy = self.normalize_voyage(voyage)
        all_voyages = list(dict.fromkeys(self._row_voyage(r) for r in rows if self._row_voyage(r)))
        picked = [r for r in rows if self._row_voyage(r) == voy] if voy else rows
        if not picked:
            raise NoSuchVoyage(
                f"{ref} 在 {used_month} 没有航次「{voyage}」;该船期表里的航次:"
                f"{'、'.join(all_voyages) or '无'}")

        rec = VoyageRecord(
            query_vessel=self.normalize_vessel(vessel),
            query_voyage=voyage,
            status=ScheduleStatus.OK,
            vessel_name=self._row_vessel(picked[0]) or ref.name,
            vessel_code=ref.code,
            service="",
            voyage_no=voy or "",
            available_voyages=all_voyages,
            detail_url=self.detail_url(ref.code, used_month),
        )
        for i, r in enumerate(picked, start=1):
            rec.port_calls.append(PortCall(
                seq=i,
                port_name=r[1] if len(r) > 1 else "",
                port_code="",
                terminal=r[2] if len(r) > 2 else "",
                arrival=self._dt(r, 3, 4),
                berth=self._dt(r, 5, 6),
                departure=self._dt(r, 7, 8),
                voyage_no=self._row_voyage(r),
                remark=r[9] if len(r) > 9 else "",
            ))
        bits = [f"{used_month} 船期"]
        if not voy:
            bits.append("未指定航次,已列出该船全部航次:" + ("、".join(all_voyages) or "无"))
        bits.append(f"挂靠 {len(rec.port_calls)} 个港次")
        if rec.port_calls:
            bits.append(f"首港 {rec.port_calls[0].port_name} {rec.port_calls[0].arrival}".strip())
            bits.append(f"末港 {rec.port_calls[-1].port_name} {rec.port_calls[-1].arrival}".strip())
        rec.message = " · ".join(x for x in bits if x)
        return rec

    # ---- 页面解析 ----
    def _fetch_rows(self, session: requests.Session, code: str, month: str) -> list[list[str]]:
        try:
            resp = session.get(f"{self.base_url}/Schedule/VesselSchedule",
                               params={"vsl": code, "yyyymm": month},
                               timeout=self.request_timeout)
        except requests.RequestException as e:
            raise ScheduleError(f"网络请求失败: {e}") from e
        if resp.status_code != 200:
            raise ScheduleError(f"船期页返回 HTTP {resp.status_code}")
        return self._parse_rows(resp.text)

    @staticmethod
    def _parse_rows(html: str) -> list[list[str]]:
        """取 #tblListBody 里的数据行(服务端渲染,列见文件头注释)。"""
        m = re.search(r'<tbody[^>]*id="tblListBody"[^>]*>(.*?)</tbody>', html, re.S | re.I)
        if not m:
            return []
        out: list[list[str]] = []
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S | re.I):
            cells = [_cell(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)]
            if any(cells):
                out.append(cells)
        return out

    @staticmethod
    def _row_voyage(row: list[str]) -> str:
        """第 0 列形如 "QINGDAO VOYAGER / 2606N" → 取航次部分。"""
        if not row:
            return ""
        part = row[0].split("/")
        return part[-1].strip().upper() if len(part) > 1 else ""

    @staticmethod
    def _row_vessel(row: list[str]) -> str:
        if not row:
            return ""
        return row[0].split("/")[0].strip()

    @staticmethod
    def _dt(row: list[str], i: int, j: int) -> str:
        """把"日期 + 星期"两列合成一个字符串(如 2026-09-14 14:00 (Mon))。"""
        if len(row) <= i:
            return ""
        val = row[i].strip()
        day = row[j].strip() if len(row) > j else ""
        return f"{val} ({day})" if val and day else val

    def detail_url(self, vessel: str = "", voyage: str = "") -> str:
        """官网核查链接:平台是 GET 表单,直接带 vsl+yyyymm 就能打开结果页。"""
        if vessel and len(vessel) <= 8 and re.fullmatch(r"[A-Za-z0-9]+", vessel or ""):
            today = date.today()
            month = voyage if re.fullmatch(r"\d{6}", voyage or "") else f"{today.year}{today.month:02d}"
            return f"{self.base_url}/Schedule/VesselSchedule?vsl={vessel}&yyyymm={month}"
        return f"{self.base_url}/Schedule/VesselSchedule"


class SinokorScheduleAdapter(_KrEbizScheduleAdapter):
    key = "sinokor"
    display_name = "长锦商船 Sinokor 船期"
    base_url = "https://ebiz.sinokor.co.kr"
    home_url = "https://ebiz.sinokor.co.kr/Schedule/VesselSchedule"
    help_text = (
        "按「船名 + 航次」查长锦船期(船名至少 3 个字符,支持联想;航次如 2606N)。\n"
        "航次留空则列出该船当月全部航次。数据来自长锦 e-Service 公开船期页,无需登录/浏览器。"
    )


class HeungAScheduleAdapter(_KrEbizScheduleAdapter):
    key = "heung_a"
    display_name = "兴亚海运 Heung-A 船期"
    base_url = "https://ebiz.heungaline.com"
    home_url = "https://ebiz.heungaline.com/Schedule/VesselSchedule"
    help_text = (
        "按「船名 + 航次」查兴亚船期(与长锦同一套 e-Service 平台,船名至少 3 个字符)。\n"
        "航次留空则列出该船当月全部航次。无需登录/浏览器。"
    )
    example_vessel = "LAEM CHABANG VOYAGER"
    example_voyage = ""
    voyage_hint = "如 2606N;留空=全部航次"


# ------------------------------------------------------------------ 备注
# 未确认项(不推测):
#   · yyyymm 的精确语义:实测 202609 会带出 7-8 月的航次(不是严格当月),故适配器按"围绕该月"处理,
#     必要时才查下一个月;官网未给出说明;
#   · 航次号规则(如 2606N 的 N/S/E/W 含义):官网未公开,适配器只做原样匹配;
#   · /Schedule/PortSchedule(按港口)与 /Schedule/TerminalInfo(码头)未接入 —— 本次只做"按船"。
