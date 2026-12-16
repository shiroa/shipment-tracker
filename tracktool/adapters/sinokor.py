"""长锦商船 Sinokor e-Service 货物跟踪适配器。

站点: https://ebiz.sinokor.co.kr/Tracking?blno={提单号}&cntrno=
页面为 ASP.NET MVC 服务端渲染,数据主要在 #tblResult 事件表与 Schedule 区块。
注意:不带浏览器 Accept-Language 头访问会返回 HTTP 500,因此必须先预热首页并携带完整请求头。
"""
from __future__ import annotations

import re

import requests
from bs4 import BeautifulSoup

from ..models import (
    ContainerInfo,
    TrackEvent,
    TrackRecord,
    TrackStatus,
)
from .base import AdapterError, BaseAdapter, NotFoundError, ParseError

_BLNO_RE = re.compile(r"^[A-Z0-9]{6,20}$")
_CNTR_RE = re.compile(r"^[A-Z]{4}\d{7}$")
_DT_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+[A-Za-z]{3}\s+(\d{2}:\d{2})")
_RUNTIME_ERR_MARK = "런타임 오류"


class SinokorAdapter(BaseAdapter):
    key = "sinokor"
    display_name = "长锦商船 Sinokor e-Service"
    id_label = "提单号 / B-L No."
    home_url = "https://ebiz.sinokor.co.kr/"
    help_text = "直接粘贴 16 位提单号(如 SNKO000000000001),每行一个;可只填提单号查询。"
    id_pattern_hint = "^SNKO\\d{12}$"
    example_id = "SNKO000000000001"

    request_timeout = 30.0
    warmup_url = "https://ebiz.sinokor.co.kr/"

    # ---- 实现 ----
    def detail_url(self, sid: str) -> str:
        # 长锦与兴亚同平台,支持按提单号直达结果页
        return f"{self.home_url}Tracking?blno={sid}&cntrno="

    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        if not _BLNO_RE.match(sid):
            raise AdapterError("单号格式不合法(应为 6-20 位字母数字)")

        url = f"{self.home_url}Tracking?blno={sid}&cntrno="
        try:
            resp = session.get(url, timeout=self.request_timeout)
        except requests.RequestException as e:
            raise AdapterError(f"网络请求失败: {e}") from e

        if resp.status_code != 200:
            raise AdapterError(f"站点返回 HTTP {resp.status_code}")
        html = resp.text
        if _RUNTIME_ERR_MARK in html and "customErrors" in html:
            raise AdapterError("站点返回运行时错误(可能被限流),请稍后重试")

        try:
            return self._parse(sid, html)
        except NotFoundError:
            raise
        except ParseError:
            raise
        except Exception as e:  # noqa: BLE001
            raise ParseError(f"页面解析失败: {e}") from e

    # ---- 解析 ----
    def _parse(self, sid: str, html: str) -> TrackRecord:
        soup = BeautifulSoup(html, "lxml")

        # 1) 事件表:以 #tblResult 为准(页面其他区域存在结构相似表格,必须限定范围)
        tbl = soup.find("table", id="tblResult")
        rows = []
        if tbl:
            tbody = tbl.find("tbody") or tbl
            for tr in tbody.find_all("tr", recursive=False):
                tds = tr.find_all("td", recursive=False)
                if len(tds) < 4:
                    continue
                rows.append(
                    {
                        "label": _txt(tds[0]),
                        "ref": _txt(tds[1]),
                        "loc": _txt(tds[2]),
                        "dt": _txt(tds[3]),
                    }
                )
        if not rows:
            raise NotFoundError("该提单号在站点没有跟踪记录(或单号不存在)")

        events: list[TrackEvent] = []
        containers: list[ContainerInfo] = []
        seen_cntrs: set[str] = set()

        for r in rows:
            raw = r["label"]
            base = re.sub(r"\s*\(\d+/\d+\)\s*$", "", raw).strip()
            ev = TrackEvent(
                label=_map_label(base),
                reference=r["ref"],
                location=r["loc"],
                datetime=r["dt"],
                raw_label=base,
            )
            events.append(ev)
            if _CNTR_RE.match(r["ref"]) and r["ref"] not in seen_cntrs:
                seen_cntrs.add(r["ref"])
                containers.append(
                    ContainerInfo(number=r["ref"], full_empty="", note="")
                )

        rec = TrackRecord(query_id=sid, source_key=self.key, events=events)

        # 2) 主要事件语义
        dep = next((e for e in events if e.raw_label == "Departure"), None)
        arr = next((e for e in events if e.raw_label.startswith("Arrival")), None)

        if dep:
            rec.pol = dep.location
            rec.etd = _norm_dt(dep.datetime)
            rec.vessel_voyage = dep.reference
        if arr:
            rec.pod = arr.location
            rec.eta = _norm_dt(arr.datetime)
            rec.eta_scheduled = "(Scheduled)" in arr.raw_label
            if not rec.vessel_voyage:
                rec.vessel_voyage = arr.reference
            rec.status = (
                TrackStatus.OK_SCHEDULED if rec.eta_scheduled else TrackStatus.OK_ARRIVED
            )
        else:
            rec.status = TrackStatus.NO_ARRIVAL
            rec.message = "尚未出现到港事件"

        # 3) Schedule 区块补充:航线服务 / 航程天数 / 港口城市
        sched_text = ""
        sched_panel = soup.find("label", string=re.compile(r"Schedule Info"))
        if sched_panel:
            panel = sched_panel.find_parent(class_=lambda c: c and "panel" in c) or sched_panel.parent
            sched_text = panel.get_text(" ", strip=True)
        m = re.search(r"viewSvcRoute\('([^']+)'\)", html)
        if m:
            rec.service = m.group(1)
        m = re.search(r"(\d+)\s*Days", sched_text or "")
        if not m:
            m = re.search(r"(\d+)\s*Days", html)
        if m:
            rec.service = (rec.service + " / " if rec.service else "") + f"{m.group(1)}天"
        # 港口城市(取 Schedule 前两处 <b> 城市名,尽量不与码头重复)
        if sched_text:
            bolds = [b.get_text(" ", strip=True) for b in panel.select("b")]
            cities = [b for b in bolds if not re.search(r"Terminal|PIER|SRP|NBCT|HLT|TLT|Depot", b, re.I)]
            if not rec.pol and cities:
                rec.pol = cities[0]
            if not rec.pod and len(cities) > 1:
                rec.pod = cities[-1]

        # 4) 容器类型信息(divCntrInfo)
        cntr_div = soup.find(id="divCntrInfo")
        if cntr_div:
            for tr in cntr_div.find_all("tr"):
                tds = [td.get_text(" ", strip=True) for td in tr.find_all("td", recursive=False)]
                if len(tds) >= 2 and _CNTR_RE.match(tds[0]):
                    c = next((x for x in containers if x.number == tds[0]), None)
                    if c:
                        c.type_size = tds[1] if len(tds) > 1 else ""
                        c.coc_soc = tds[2] if len(tds) > 2 else ""
                        c.full_empty = tds[3] if len(tds) > 3 else ""
                    else:
                        containers.append(ContainerInfo(number=tds[0], type_size=tds[1] if len(tds) > 1 else ""))
            # 类型汇总行: 40HQ DRY | 1 | COC | Full | N
            for tr in cntr_div.find_all("tr"):
                tds = [td.get_text(" ", strip=True) for td in tr.find_all("td", recursive=False)]
                if len(tds) >= 5 and not _CNTR_RE.match(tds[0]) and tds[0]:
                    for c in containers:
                        if not c.type_size:
                            c.type_size = tds[0]
                        if not c.qty:
                            try:
                                c.qty = int(tds[1])
                            except ValueError:
                                pass
        rec.containers = containers
        return rec


# ---- helpers ----

def _txt(node) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()


def _norm_dt(raw: str) -> str:
    m = _DT_RE.search(raw)
    return f"{m.group(1)} {m.group(2)}" if m else raw.strip()


def _map_label(base: str) -> str:
    """站点英文标签 → 中文展示。"""
    mapping = {
        "Pickup": "提箱",
        "Return": "重箱进场",
        "Inland": "内陆拖运",
        "Surrendered": "电放 / 交单",
        "Sea Way Bill": "海运单签发",
        "Departure": "开船",
        "Arrival (Scheduled)": "预计到港",
        "Arrival": "实际到港",
        "Gate In": "进闸",
        "Gate Out": "出闸",
        "Loaded on Vessel": "装船",
        "Discharged": "卸船",
    }
    return mapping.get(base, base)
