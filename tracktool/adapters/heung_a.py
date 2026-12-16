"""兴亚海运 Heung-A Line e-Service 货物跟踪适配器。

────────────────────────────────────────────────────────────────────────
号码归属:HASL 前缀 = 兴亚海运(Heung-A Shipping Co., Ltd. / Heung-A Line)
  依据 1:提单号前缀资料「兴亚,前缀一般是 HASLNR」;
  依据 2:FreightMango 船司库条目 "Heung-A Shipping line (HASL)";
  依据 3(**决定性**):把号码投入兴亚官方 e-Service,9/9 命中并返回真实轨迹。
────────────────────────────────────────────────────────────────────────
站点沿革(因此入口与老资料不同):
  · 兴亚的集装箱业务已与长锦商船(Sinokor,同属长锦集团)整合,共用同一套 e-Service 平台;
  · 旧入口 http://ebiz.heung-a.com/Tracking 已停用(主机仅返回 IIS 404,HTTPS 亦不通);
  · 现行入口:官网 http://www.heungaline.com/ → E-Service → https://ebiz.heungaline.com/
  · 该平台与长锦 e-Service 完全同构(Schedule / Booking / Tracking + `#tblResult` 事件表),
    故本适配器**沿用 sinokor.py 的查询与解析方式**,仅替换域名并细化事件语义。

查询方式(实测可用,免登录):
    GET https://ebiz.heungaline.com/Tracking?blno={提单号}&cntrno=
    服务端渲染 HTML:事件在 `#tblResult`(Event | Container No. or Vessel/Voyage | Location | Date&Time),
    箱型在 `#divCntrInfo`,航线服务在 `viewSvcRoute('PCI2')` 与 "N Days"。
注意:需先预热首页并携带浏览器 Accept-Language 头(否则可能返回 HTTP 500)。

与长锦的差异(实测修正):同一套标签在出口段与进口段含义不同 ——
    出口段 Pickup=提空箱、Return=重箱进场;
    进口段(到港之后)Pickup=提重箱(提货)、Return=还空箱。
本适配器按事件相对 Departure/Arrival 的位置区分两端,避免把提货写成"提空箱"。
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

_HOME = "https://ebiz.heungaline.com/"
_BLNO_RE = re.compile(r"^HASL[A-Z0-9]{6,16}$")
_BLNO_LOOSE_RE = re.compile(r"^[A-Z0-9]{6,20}$")
_CNTR_RE = re.compile(r"^[A-Z]{4}\d{7}$")
_DT_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+[A-Za-z]{3}\s+(\d{2}:\d{2})")
_RUNTIME_ERR_MARK = "런타임 오류"

# 站点英文标签 → 中文(与出口/进口无关的固定项)
_MAP = {
    "Sea Way Bill": "海运单签发",
    "Departure": "开船",
    "Arrival (Scheduled)": "预计到港",
    "Arrival": "实际到港",
    "A/N Issued": "到货通知",
    "D/O Issued": "提货单签发",
    "Gate In": "进闸",
    "Gate Out": "出闸",
    "Loaded on Vessel": "装船",
    "Discharged": "卸船",
    "Surrendered": "电放 / 交单",
    "Inland": "内陆拖运",
}


class HeungAAdapter(BaseAdapter):
    key = "heung_a"
    display_name = "兴亚海运 Heung-A Line e-Service"
    id_label = "提单号 / B-L No."
    home_url = _HOME
    help_text = (
        "直接粘贴兴亚海运提单号(如 HASLK00000000000),每行一个。\n"
        "注:兴亚集装箱业务已并入长锦集团平台,查询走其官方 e-Service(ebiz.heungaline.com)。"
    )
    id_pattern_hint = r"^HASL[A-Z0-9]{6,16}$"
    example_id = "HASLK00000000000"

    request_timeout = 30.0
    warmup_url = _HOME

    def detail_url(self, sid: str) -> str:
        # 该站支持按提单号直达结果页,详情里点击即可人工核对
        return f"{self.home_url}Tracking?blno={sid}&cntrno="

    # ---- 查询 ----
    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        sid = (sid or "").strip().upper()
        if not _BLNO_LOOSE_RE.match(sid):
            raise AdapterError("单号格式不合法(应为 6-20 位字母数字)")
        if not _BLNO_RE.match(sid):
            # 非 HASL 开头也允许查(可能粘贴了其他形态的兴亚单号),但提示一下前缀
            pass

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
        except (NotFoundError, ParseError):
            raise
        except Exception as e:  # noqa: BLE001
            raise ParseError(f"页面解析失败: {e}") from e

    # ---- 解析 ----
    def _parse(self, sid: str, html: str) -> TrackRecord:
        soup = BeautifulSoup(html, "lxml")

        rows = self._rows(soup)
        if not rows:
            raise NotFoundError("该提单号在兴亚 e-Service 没有跟踪记录(或单号不存在)")

        # 事件相对位置:用于区分出口段/进口段(Pickup、Return 两端含义不同)
        idx_dep = next((i for i, r in enumerate(rows) if r["base"] == "Departure"), None)
        idx_arr = next((i for i, r in enumerate(rows) if r["base"].startswith("Arrival")), None)

        events: list[TrackEvent] = []
        containers: list[ContainerInfo] = []
        seen: set[str] = set()
        for i, r in enumerate(rows):
            is_import = idx_arr is not None and i > idx_arr
            events.append(TrackEvent(
                label=_label(r["base"], is_import),
                reference=r["ref"],
                location=r["loc"],
                datetime=r["dt"],
                raw_label=r["base"],
            ))
            if _CNTR_RE.match(r["ref"]) and r["ref"] not in seen:
                seen.add(r["ref"])
                containers.append(ContainerInfo(number=r["ref"]))

        rec = TrackRecord(query_id=sid, source_key=self.key, events=events)
        self._fill_route(rec, rows, idx_dep, idx_arr)
        self._fill_service(rec, soup, html)
        self._fill_containers(rec, soup, containers)
        # 站点行序把 A/N、D/O 排在到港之后(日期却在之前),按时间重排更好读
        rec.events.sort(key=lambda e: e.datetime or "9999")
        if rec.status != TrackStatus.NO_ARRIVAL:
            rec.message = f"{len(rec.containers)} 箱 · 共 {len(rec.events)} 个动态"
        return rec

    @staticmethod
    def _rows(soup: BeautifulSoup) -> list[dict]:
        """以 #tblResult 为准(页面其他区域有结构相似表格,必须限定范围)。"""
        tbl = soup.find("table", id="tblResult")
        out = []
        if not tbl:
            return out
        for tr in (tbl.find("tbody") or tbl).find_all("tr", recursive=False):
            tds = tr.find_all("td", recursive=False)
            if len(tds) < 4:
                continue
            raw = _txt(tds[0])
            out.append({
                "base": re.sub(r"\s*\(\d+/\d+\)\s*$", "", raw).strip(),
                "raw": raw,
                "ref": _txt(tds[1]),
                "loc": _txt(tds[2]),
                "dt": _txt(tds[3]),
            })
        return out

    @staticmethod
    def _fill_route(rec: TrackRecord, rows: list[dict],
                    idx_dep: int | None, idx_arr: int | None) -> None:
        dep = rows[idx_dep] if idx_dep is not None else None
        arr = rows[idx_arr] if idx_arr is not None else None
        if dep:
            rec.pol = dep["loc"]
            rec.etd = _norm_dt(dep["dt"])
            rec.vessel_voyage = dep["ref"]
        if arr:
            rec.pod = arr["loc"]
            rec.eta = _norm_dt(arr["dt"])
            rec.eta_scheduled = "(Scheduled)" in arr["raw"]
            if not rec.vessel_voyage:
                rec.vessel_voyage = arr["ref"]
            rec.status = (TrackStatus.OK_SCHEDULED if rec.eta_scheduled
                          else TrackStatus.OK_ARRIVED)
        else:
            rec.status = TrackStatus.NO_ARRIVAL
            rec.message = "尚未出现到港事件"
        # 多程:若开船/到港船名不同,串成航程链
        if dep and arr and dep["ref"] and arr["ref"] and dep["ref"] != arr["ref"]:
            rec.vessel_voyage = f"{dep['ref']} → {arr['ref']}"

    @staticmethod
    def _fill_service(rec: TrackRecord, soup: BeautifulSoup, html: str) -> None:
        m = re.search(r"viewSvcRoute\('([^']+)'\)", html)
        svc = m.group(1) if m else ""
        m = re.search(r"(\d+)\s*Days", html)
        days = f"{m.group(1)}天" if m else ""
        rec.service = " / ".join(x for x in (svc, days) if x)

    @staticmethod
    def _fill_containers(rec: TrackRecord, soup: BeautifulSoup,
                         containers: list[ContainerInfo]) -> None:
        box = soup.find(id="divCntrInfo")
        if box:
            for tr in box.find_all("tr"):
                tds = [_txt(td) for td in tr.find_all("td", recursive=False)]
                if len(tds) >= 2 and _CNTR_RE.match(tds[0]):
                    c = next((x for x in containers if x.number == tds[0]), None)
                    if c is None:
                        c = ContainerInfo(number=tds[0])
                        containers.append(c)
                    c.type_size = tds[1] if len(tds) > 1 else ""
                    c.coc_soc = tds[2] if len(tds) > 2 else ""
                    c.full_empty = tds[3] if len(tds) > 3 else ""
            # 箱型汇总行: 20' Reefer | 1 | COC | Full | N
            for tr in box.find_all("tr"):
                tds = [_txt(td) for td in tr.find_all("td", recursive=False)]
                if len(tds) >= 5 and tds[0] and not _CNTR_RE.match(tds[0]):
                    for c in containers:
                        if not c.type_size:
                            c.type_size = tds[0]
                        if not c.qty:
                            try:
                                c.qty = int(tds[1])
                            except ValueError:
                                pass
        rec.containers = containers


# ---- helpers ----

def _txt(node) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()


def _norm_dt(raw: str) -> str:
    m = _DT_RE.search(raw or "")
    return f"{m.group(1)} {m.group(2)}" if m else (raw or "").strip()


def _label(base: str, is_import: bool) -> str:
    """站点标签 → 中文;Pickup/Return 按出口段/进口段区分含义。"""
    if base.startswith("Pickup"):
        return "提重箱(提货)" if is_import else "提空箱"
    if base.startswith("Return"):
        return "还空箱" if is_import else "重箱进场"
    return _MAP.get(base, base)
