"""长荣海运 Evergreen(ShipmentLink)货物跟踪适配器。

流程:老式 Java Servlet 表单。
GET  https://ct.shipmentlink.com/servlet/TDB1_CargoTracking.do    (取 JSESSIONID)
POST 同 URL,字段: SEL=s_bl / TYPE=BL / BL={单号 12 位} 等。

关键:页面/服务端接受的是 "EGLV + 12 位数字"(16 字符)提单中的**后 12 位纯数字**;
支持按 箱号(11 位,4 字母+7 数字)/ 订舱号(12 位数字)查询。
响应为服务端渲染 HTML 结果页(经典 table 布局),无验证码(页面引用 captcha 组件但查询不触发)。
"""
from __future__ import annotations

import re
from html import unescape

import requests
from bs4 import BeautifulSoup

from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import PROXY_DIRECT, AdapterError, BaseAdapter, NotFoundError

_PAGE = "https://ct.shipmentlink.com/servlet/TDB1_CargoTracking.do"

# Evergreen 单号形态
_BL16 = re.compile(r"^EGLV\d{12}$", re.I)      # EGLV + 12 位数字(总 16)
_BL12 = re.compile(r"^\d{12}$")                # 系统内 12 位数字
_CNTR = re.compile(r"^[A-Z]{4}\d{7}$", re.I)   # 箱号 11 位

_MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}
_DATE_RE = re.compile(r"([A-Z]{3})-(\d{2})-(\d{4})")
_ALERT_RE = re.compile(r"alert\(\s*'([^']*)'\s*\)")
_NO_DATA_MARK = "No information on"


def _norm_date(raw: str) -> str:
    """SEP-10-2026 -> 2026-09-10;也兼容 2026/09/10 等。"""
    if not raw:
        return ""
    raw = raw.strip()
    m = _DATE_RE.search(raw.upper())
    if m:
        mon = _MONTHS.get(m.group(1))
        if mon:
            return f"{m.group(3)}-{mon:02d}-{m.group(2)}"
    m2 = re.search(r"(\d{4})/(\d{1,2})/(\d{1,2})", raw)
    if m2:
        return f"{m2.group(1)}-{int(m2.group(2)):02d}-{int(m2.group(3)):02d}"
    return raw


class EvergreenAdapter(BaseAdapter):
    key = "evergreen"
    display_name = "长荣海运 Evergreen(ShipmentLink)"
    id_label = "提单号 / 箱号"
    home_url = "https://www.shipmentlink.com/"
    help_text = (
        "支持:① EGLV 开头提单号(如 EGLV000000000000,自动取后 12 位查询);"
        "② 12 位数字单号;③ 11 位箱号(4 字母+7 数字)。每行一个。"
    )
    example_id = "EGLV000000000000"
    request_timeout = 30.0
    warmup_url = _PAGE
    # 长荣域名走本机代理会 100% 握手失败(实测 2026-09-21:走系统代理 127.0.0.1:7897 → SSLError ×3;
    # 直连 → HTTP 200 ×3),故本数据源默认忽略代理直连。
    # 如某环境必须走代理,可用 TRACKTOOL_PROXY_EVERGREEN=system 覆盖。
    proxy_mode = PROXY_DIRECT

    def create_session(self) -> requests.Session:
        s = super().create_session()
        s.headers["Accept-Language"] = "en-US,en;q=0.9"
        return s

    # ---- 主流程 ----
    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        sid = sid.strip().upper()
        kind, doc = self._classify(sid)
        if kind is None:
            raise AdapterError(
                "单号格式无法识别:请输入 EGLV 开头的提单号、12 位数字单号或 11 位箱号"
            )

        last = self._post(session, kind, doc)
        # BL 无结果时按订舱号再试一次(两者同为 12 位数字)
        if last and kind == "BL" and "No information" in last and _BL12.match(doc):
            last = self._post(session, "BK", doc)
        if last is None:
            raise NotFoundError("该单号在长荣海运无查询结果(或单号不存在)")
        return self._parse(sid, last)

    def _classify(self, sid: str):
        if _BL16.match(sid):
            return "BL", sid[4:]                 # 去掉 EGLV 前缀
        if _BL12.match(sid):
            return "BL", sid
        if _CNTR.match(sid):
            return "CNTR", sid
        return None, None

    def _post(self, session: requests.Session, kind: str, doc: str):
        if kind == "BL":
            data = {"SEL": "s_bl", "TYPE": "BL", "BL": doc, "CNTR": "", "bkno": ""}
        elif kind == "CNTR":
            data = {"SEL": "s_cntr", "TYPE": "CNTR", "BL": "", "CNTR": doc, "bkno": ""}
        else:
            data = {"SEL": "s_bk", "TYPE": "BK", "BL": "", "CNTR": "", "bkno": doc}
        try:
            resp = session.post(_PAGE, data=data, timeout=self.request_timeout)
        except requests.RequestException as e:
            raise AdapterError(f"网络请求失败: {e}") from e
        if resp.status_code != 200:
            raise AdapterError(f"接口返回 HTTP {resp.status_code}")
        text = resp.text

        m = _ALERT_RE.search(text)
        if m:
            msg = unescape(m.group(1))
            if "not valid" in msg.lower():
                raise AdapterError(f"长荣系统校验拒绝该单号: {msg}")
            return None
        if _NO_DATA_MARK in text:
            return None
        if "Estimated Date of Arrival" not in text and "Vessel Voyage on B/L" not in text:
            return None
        return text

    # ---- 解析 ----
    def _parse(self, sid: str, html: str) -> TrackRecord:
        soup = BeautifulSoup(html, "lxml")
        rec = TrackRecord(query_id=sid, source_key=self.key)

        def th_value(label: str) -> str:
            for th in soup.find_all("th"):
                if th.get_text(" ", strip=True) == label:
                    td = th.find_next_sibling("td")
                    return _txt(td) if td else ""
            return ""

        # 概要
        bl_no = th_value("B/L No.").replace(" ", "")
        rec.vessel_voyage = th_value("Vessel Voyage on B/L") or ""
        rec.pol = th_value("Port of Loading") or th_value("Place of Receipt")
        rec.pod = th_value("Port of Discharge") or th_value("Place of Delivery")
        ob = th_value("Estimated On Board Date")

        # ETA: "Estimated/Actual Date of Arrival at Destination : SEP-10-2026"
        eta_raw = ""
        eta_est = True
        for td in soup.find_all("td"):
            t = td.get_text(" ", strip=True)
            m = re.search(r"(Estimated|Actual)?\s*Date of Arrival at Destination\s*:?\s*([A-Z]{3}-\d{2}-\d{4})", t)
            if m:
                eta_raw = m.group(2)
                eta_est = (m.group(1) or "Estimated") != "Actual"
                break
        if eta_raw:
            rec.eta = _norm_date(eta_raw)
            rec.eta_scheduled = eta_est
            rec.status = TrackStatus.OK_SCHEDULED if eta_est else TrackStatus.OK_ARRIVED

        # 事件
        if ob:
            rec.events.append(TrackEvent(
                label="预计装船" if "Estimated" in (th_value_marker(soup, "Estimated On Board Date") or "E") else "装船",
                reference=rec.vessel_voyage,
                location=rec.pol,
                datetime=_norm_date(ob),
                raw_label="OB",
            ))
        # 中转计划(Plan Moves):预计到港船/港/日
        for tbl in soup.find_all("table"):
            heads = [th.get_text(" ", strip=True) for th in tbl.find_all("th")]
            if "Estimated Arrival Date" in heads:
                for tr in tbl.find_all("tr"):
                    tds = [td.get_text(" ", strip=True) for td in tr.find_all("td", recursive=False)]
                    if len(tds) >= 3 and _DATE_RE.search(tds[0].upper()):
                        loc = tds[1].strip(" \xa0") or rec.pod
                        rec.events.append(TrackEvent(
                            label="预计到港(中转计划)",
                            reference=tds[2].strip(" \xa0") if len(tds) > 2 else rec.vessel_voyage,
                            location=loc,
                            datetime=_norm_date(tds[0]),
                            raw_label="PLAN_ARR",
                        ))
                        if not rec.eta:
                            rec.eta = _norm_date(tds[0])
                            rec.eta_scheduled = True
                            rec.status = TrackStatus.OK_SCHEDULED
                        if not rec.pod:
                            rec.pod = loc
                break

        # 容器表
        for tbl in soup.find_all("table"):
            heads = [th.get_text(" ", strip=True) for th in tbl.find_all("th")]
            if "Container No." in heads and "Current Status" in heads:
                for tr in tbl.find_all("tr"):
                    tds = [td for td in tr.find_all("td", recursive=False)]
                    texts = [_txt(x) for x in tds]
                    if len(tds) >= 8:
                        m_no = re.search(r"\b[A-Z]{4}\d{7}\b", texts[0] or "")
                        if m_no:
                            no = m_no.group(0)
                            rec.containers.append(ContainerInfo(
                                number=no,
                                type_size=texts[1],
                                coc_soc="",
                                full_empty="",
                                note=f"seal {texts[2]}" if len(texts) > 2 and texts[2] else "",
                            ))
                            status = texts[7] if len(texts) > 7 else ""
                            dt = texts[8] if len(texts) > 8 else ""
                            rec.events.append(TrackEvent(
                                label="最新箱状态",
                                reference="",
                                location=status,
                                datetime=_norm_date(dt),
                                raw_label="CNTR_STATUS",
                            ))
                break

        if not rec.events and not rec.eta and not rec.containers:
            raise NotFoundError("该单号在长荣海运无查询结果(或单号不存在)")
        if not rec.status or rec.status == TrackStatus.ERROR:
            # 运输完成后官网不再显示 "Arrival at Destination" 行,
            # 用"最新箱状态"判断是否已完成,避免误报成"无到港事件"
            done_kw = ("empty container returned", "empty returned", "delivered",
                       "discharged", "gate out full", "container returned")
            status_txt = ""
            for e in rec.events:
                if e.raw_label == "CNTR_STATUS":
                    status_txt = f"{e.location} {e.datetime}".strip()
                    break
            if any(k in status_txt.lower() for k in done_kw):
                rec.status = TrackStatus.OK_ARRIVED
                rec.message = (rec.message + "; " if rec.message else "") + \
                    f"运输已完成({status_txt}),官网已不再显示到港日期"
            else:
                rec.status = TrackStatus.NO_ARRIVAL
                rec.message = "页面未给出到港日期(可能仍在订舱/装船阶段)"
        if bl_no:
            rec.message = (rec.message + "; " if rec.message else "") + f"B/L {bl_no}"
        return rec


def _txt(node) -> str:
    if node is None:
        return ""
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip(" \xa0&nbsp;")


def th_value_marker(soup, label: str):
    """返回是否存在含该文本的 th(辅助判断 Estimated 前缀)。"""
    for th in soup.find_all("th"):
        if th.get_text(" ", strip=True) == label:
            return label
    return None
