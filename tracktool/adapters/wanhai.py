"""万海航运 WAN HAI 适配器 —— 浏览器桥(Incapsula/Imperva 防护)。

═══════════════════════════════════════════════════════════════════════════
为什么用浏览器:官网 www.wanhai.com 在 **Incapsula(Imperva)** 后面
  (`_Incapsula_Resource` + `visid_incap_2473297` cookie),纯 HTTP 连首页都 **403**
  (响应仅 ~880 字节 + `Request unsuccessful. Incapsula incident ID`)。程序通过本机 Chrome
  打开官网,由页面完成校验后再读取结果。

查询通路(2026-10 实测):
  ⚠️ 踩过的坑:直接 GET 明细重定向页
      `/views/cargo_track_v2/tracking_data_page_by_bl_redirect.xhtml?ref_no=<BL>&ref_type=MFT`
      **只在会话里刚搜过这票时才有效**(它靠服务端检索状态渲染出 autoLink 再自动点开);
      冷会话会一直停在 `loading...`。所以本适配器走**完整三步**:
    ① GET 首页 → 打开官网并通过校验 + 取表单 cargoTrackV2Bean 的 javax.faces.ViewState
    ② 页内 fetch POST /views/quick/cargo_tracking.xhtml
         cargoTrackV2Bean=cargoTrackV2Bean & q_ref_no1=<单号>
         & quick_ctnr_query=Query & javax.faces.ViewState=<上一步的>
       → 返回结果列表 HTML(含 BL no. / O/B date / Voyage / Vessel Name 与 "B/L Data" 链接)
       —— 这一步同时把"检索状态"记到服务端会话里;若列表里没有该单号 ⇒ 查无
    ③ 再导航到上面那个 `_redirect` 页 → 它自动跳到
       /views/cargo_track_v2/tracking_data_page_by_bl.xhtml(服务端渲然,约 2 秒)
     订舱号:BK 用 tracking_data_page_by_booking_redirect.xhtml?...&ref_type=BKG(未确认,见文件尾)

页面结构(实测 B/L 120GA00001):
  表2:`BL no. | 120GA00001 | B/L Issue Date | 2026/10/06 00:00:00 | B/L Type | Telex Release`
  表3:`Vessel Name | ZHONG GU DONG HAI | Voyage | N640`
  表4:`Gate-in Date Of the last Container | 2026/09/24`
  表5(港口链,每行 5 列):`Place of Receipt / Port of Loading / Port of Discharging /
        Place of Delivery / Final Destination` → `地点 | 船名/航次 | Estimated Departure|Arrival Date | 日期`
  表7(箱信息):`序号 | 箱号 | 箱型/箱型/高度 | 封号 | 限重 | 货重 | 件数/重量 | 当前状态 | 状态时间`

实测样例:`120GA00001` → ZHONG GU DONG HAI / N640,西哈努克(KH) 2026/10/06 开船,
        上海(CN) **预计 2026/10/22 到港**,箱 WHSU0000001(20' DRY),当前"已装船"@2026/10/06 18:00。
═══════════════════════════════════════════════════════════════════════════
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from bs4 import BeautifulSoup

from ..browser import BrowserSession
from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import AdapterError, BaseAdapter, NotFoundError, ParseError

_HOME = "https://www.wanhai.com/"
_REDIRECT = ("https://www.wanhai.com/views/cargo_track_v2/"
             "tracking_data_page_by_{kind}_redirect.xhtml?ref_no={sid}&ref_type={type}")

_SEP_RE = re.compile(r"[\s\-_.]")
_CNTR_RE = re.compile(r"^[A-Z]{4}\d{7}$")
_DATE_RE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?$")

# 成功标志:明细页一定有这一行
_MARK_OK = "Port of Discharging"

# ---- 页面内 JS ----
# 读首页 cargoTrackV2Bean 表单里的 ViewState(每个表单一个,必须取对表单的)
_VIEWSTATE_JS = """(() => {
  const f = document.querySelector('form[name="cargoTrackV2Bean"]');
  const v = f && f.querySelector('input[name="javax.faces.ViewState"]');
  return v ? v.value : '';
})()"""

# 提交快捷追踪表单(JSF 回发,结果在响应体 HTML 里;同时建立服务端"检索状态",
# 后面打开明细重定向页要用到它 —— 冷会话直接开明细页会一直 loading)
_SEARCH_JS = r"""(async () => {
  const p = new URLSearchParams();
  p.set('cargoTrackV2Bean', 'cargoTrackV2Bean');
  p.set('q_ref_no1', %s);
  p.set('quick_ctnr_query', 'Query');
  p.set('javax.faces.ViewState', %s);
  const r = await fetch('/views/quick/cargo_tracking.xhtml', {
    method: 'POST', credentials: 'include',
    headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
              'Accept': 'text/html,application/xhtml+xml'},
    body: p.toString()});
  const t = await r.text();
  return JSON.stringify({status: r.status, len: t.length, html: t});
})()"""

# 当前状态(官网原文,小写子串)→ 中文
_STATUS_MAP = (
    ("loaded on board", "已装船"),
    ("discharged", "卸船"),
    ("arrived", "到港"),
    ("delivered", "已交付"),
    ("delivery", "已交付"),
    ("empty return", "还空箱"),
    ("gate in", "进场"),
    ("gate out", "出场"),
    ("received", "已收箱"),
)
_ARRIVED_KEYS = ("discharged", "delivered", "empty return")


def _norm_date(raw: str) -> str:
    """2026/10/22、2026/10/06 18:00、2026/10/06 00:00:00 → 2026-10-22 / 2026-10-06 18:00。"""
    m = _DATE_RE.match((raw or "").strip())
    if not m:
        return (raw or "").strip()
    y, mo, d, hh, mi, _ss = m.groups()
    out = f"{y}-{int(mo):02d}-{int(d):02d}"
    if hh and mi:
        out += f" {int(hh):02d}:{mi}"
    return out


def _status_cn(raw: str) -> str:
    low = (raw or "").strip().lower()
    for key, cn in _STATUS_MAP:
        if key in low:
            return cn
    return (raw or "").strip() or "事件"


class WanhaiAdapter(BaseAdapter):
    key = "wanhai"
    display_name = "万海航运 WAN HAI(浏览器桥)"
    id_label = "提单号(订舱号待确认)"
    home_url = _HOME
    help_text = (
        "支持万海 WAN HAI 的**提单号**(如 120GA00001;订舱号未确认)。\n"
        "官网有 Incapsula 防护,首次查询会自动打开一个 Chrome 窗口完成校验(约 5~10 秒),\n"
        "之后同一批次内复用该窗口。"
    )
    example_id = "120GA00001"
    id_pattern_hint = r"^\d{3}[A-Z]{2}\d{5}$"
    request_timeout = 60.0
    uses_browser = True   # 依赖本机浏览器,混合查询时走串行车道

    _profile = Path(__file__).resolve().parent.parent.parent / ".browser_profile_wanhai"
    _session_kwargs = {"port": 9411, "profile_dir": str(_profile), "headful": True}

    def create_session(self) -> BrowserSession:
        return BrowserSession(no_proxy=self.browser_no_proxy(), **self._session_kwargs)

    # ---------------------------------------------------------------- 输入
    def normalize_input(self, raw: str) -> str:
        return _SEP_RE.sub("", (raw or "").strip()).upper()

    # ---------------------------------------------------------------- 查询
    def query_one(self, sid: str, session: BrowserSession) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not sid:
            raise AdapterError("单号为空")

        # ① 首页 + ② 快捷表单检索(建立服务端检索状态,并作为"查无"的判据)
        result_html = self._search(session, sid)
        has_bl = "B/L Data" in result_html
        has_bkg = "Booking Data" in result_html
        if sid not in result_html or not (has_bl or has_bkg):
            raise NotFoundError(
                f"官网查无此单号:{sid}(快捷检索页没有可打开的明细链接;可能单号有误或该票未公开)")

        # ③ 明细:优先按提单号;若该行也提供订舱号明细,失败时再试一次(未确认通道)
        if has_bl:
            html = self._open_detail(session, sid, kind="bl", ref_type="MFT")
            if html is not None:
                return self._parse(html, sid)
        if has_bkg:
            html = self._open_detail(session, sid, kind="booking", ref_type="BKG")
            if html is not None:
                return self._parse(html, sid)
        raise NotFoundError(
            f"官网有该单号的检索记录,但没能打开明细页:{sid}(可能站点改版,或需要稍后重试)")

    def _search(self, session: BrowserSession, sid: str) -> str:
        """打开首页并提交快捷追踪表单,返回结果列表 HTML(顺带建立服务端检索状态)。"""
        if not session.goto(_HOME, ready_timeout=45):
            raise AdapterError("打开万海首页超时(请检查网络或 Incapsula 是否拦截)")
        deadline = time.time() + 40                      # 打开官网并通过校验 + JSF 表单渲染
        vs = ""
        while time.time() < deadline:
            time.sleep(2)
            vs = str(session.js(_VIEWSTATE_JS) or "")
            if vs:
                break
        if not vs:
            raise AdapterError("万海首页未就绪(拿不到 JSF ViewState,可能 Incapsula 未通过)")
        raw = session.js(_SEARCH_JS % (json.dumps(sid), json.dumps(vs)))
        try:
            data = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:
            data = {}
        if int(data.get("status") or 0) != 200:
            raise AdapterError(f"万海快捷检索失败(HTTP {data.get('status')})")
        return str(data.get("html") or "")

    def _open_detail(self, session: BrowserSession, sid: str, kind: str, ref_type: str) -> str | None:
        """打开明细重定向页(依赖上一步建立的检索状态),等它自动跳到明细;失败返回 None。"""
        url = _REDIRECT.format(kind=kind, sid=sid, type=ref_type)
        if not session.goto(url, ready_timeout=45):
            return None
        deadline = time.time() + 30
        while time.time() < deadline:
            time.sleep(2)
            try:
                html = session.html() or ""
            except Exception:                # noqa: BLE001 - 页面跳转瞬间
                continue
            if _MARK_OK in html:
                time.sleep(1)                # 再等一拍,确保箱信息表也渲染完
                try:
                    return session.html() or html
                except Exception:            # noqa: BLE001
                    return html
        return None

    # ---------------------------------------------------------------- 解析
    def _parse(self, html: str, sid: str) -> TrackRecord:
        soup = BeautifulSoup(html, "lxml")
        cells = [self._cell(td) for td in soup.find_all(["td", "th"])]
        cells = [c for c in cells if c]

        def after(label: str) -> str:
            for i, c in enumerate(cells):
                if c == label and i + 1 < len(cells):
                    return cells[i + 1]
            return ""

        def date_after(label: str) -> str:
            """取 label 之后紧跟的 'Estimated Xxx Date' 后面那个日期。"""
            for i, c in enumerate(cells):
                if c == label:
                    for j in range(i + 1, min(i + 6, len(cells))):
                        if cells[j].startswith("Estimated") and j + 1 < len(cells):
                            return _norm_date(cells[j + 1])
            return ""

        bl_no = after("BL no.")
        issue = after("B/L Issue Date")
        bl_type = after("B/L Type")
        vessel = after("Vessel Name")
        voyage = after("Voyage")
        gate_in = _norm_date(after("Gate-in Date Of the last Container"))
        pol = after("Port of Loading")
        etd = date_after("Port of Loading")
        pod = after("Port of Discharging")
        eta = date_after("Port of Discharging")
        receipt = after("Place of Receipt")
        delivery = after("Place of Delivery")

        if not bl_no and not pod:
            raise ParseError("万海明细页结构异常(没解析到 B/L no. 或卸货港)")

        containers, status_text, status_at = self._containers(soup)
        status_cn = _status_cn(status_text)
        arrived = any(k in (status_text or "").lower() for k in _ARRIVED_KEYS)
        vv = " / ".join(x for x in (vessel, voyage) if x)

        events: list[TrackEvent] = []
        if gate_in:
            events.append(TrackEvent(label="最后进场", reference="", location="",
                                     datetime=gate_in, raw_label="Gate-in Date"))
        if etd:
            events.append(TrackEvent(label="预计开船", reference=vv, location=pol,
                                     datetime=etd, raw_label="Estimated Departure Date"))
        if eta:
            events.append(TrackEvent(label="预计到港", reference=vv, location=pod,
                                     datetime=eta, raw_label="Estimated Arrival Date"))
        if status_text:
            # 状态发生地:装船类在装货港,卸船/交付类在卸货港
            st_loc = pod if arrived else (pol or pod)
            events.append(TrackEvent(label=status_cn,
                                     reference=containers[0].number if containers else "",
                                     location=st_loc, datetime=_norm_date(status_at),
                                     raw_label=status_text))
        events.sort(key=lambda e: e.datetime or "9999")

        if arrived:
            status = TrackStatus.OK_ARRIVED
        elif eta:
            status = TrackStatus.OK_SCHEDULED
        else:
            status = TrackStatus.NO_ARRIVAL

        notes = []
        if bl_type:
            notes.append(f"B/L 类型 {bl_type}")
        if issue:
            notes.append(f"签发 {_norm_date(issue).split(' ')[0]}")
        notes.append(f"{len(containers)} 箱")
        if status_text:
            notes.append(f"当前状态 {status_cn}")
        if receipt and receipt != pol:
            notes.append(f"收货地 {receipt}")
        notes.append("官网信息仅供参考")
        updated = re.search(r"data_inquire_time=(\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2})", html)

        return TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=status,
            message=" · ".join(notes),
            detail_url=_REDIRECT.format(kind="bl", sid=sid, type="MFT"),
            vessel_voyage=vv,
            service="",                      # 万海不提供航线服务代码
            receipt=receipt,
            pol=pol,
            etd=etd,
            pod=pod if pod != "---" else (delivery or ""),
            eta=eta,
            delivery=delivery,
            eta_scheduled=not arrived,
            source_updated_at=_norm_date(updated.group(1)) if updated else "",
            containers=containers,
            events=events,
        )

    def _containers(self, soup: BeautifulSoup) -> tuple[list[ContainerInfo], str, str]:
        """从"Container Information"表提取箱信息 + 第一条箱的当前状态/状态时间。"""
        out: list[ContainerInfo] = []
        status_text, status_at = "", ""
        for tr in soup.find_all("tr"):
            row = [self._cell(td) for td in tr.find_all("td")]
            idx = next((i for i, c in enumerate(row) if _CNTR_RE.match(c)), None)
            if idx is None:
                continue
            num = row[idx]
            type_size = row[idx + 1] if idx + 1 < len(row) else ""
            seal = row[idx + 2] if idx + 2 < len(row) else ""
            # 行尾两列固定是"当前状态"和"状态时间"
            st = row[-2] if len(row) >= 2 else ""
            at = row[-1] if len(row) >= 1 else ""
            note = f"封号 {seal}" if seal else ""
            out.append(ContainerInfo(number=num, type_size=type_size, qty=1, note=note))
            if not status_text and st:
                status_text, status_at = st, at
        return out, status_text, status_at

    @staticmethod
    def _cell(td) -> str:
        txt = td.get_text(" ", strip=True)
        txt = txt.replace("\xa0", " ")
        return re.sub(r"\s+", " ", txt).strip()


# ------------------------------------------------------------------ 备注
# 未确认项(不推测):
#   · 提单号编码规则:实测样例 120GA00001 = 3 位数字 + 2 位字母 + 5 位数字(11 位);
#     万海官网未公开规则,故路由规则按此形状保守匹配,且可能与其他船司形态相近 —— 误判时请手动选源;
#   · 订舱号 :booking 通道(ref_type=BKG)已接但**没有可验证的真实订舱号**;纯数字单号才会回退尝试;
#   · 箱号   :官网另有 Container Tare Weight 等页面,本轮只做提单号;箱号查询未接入;
#   · 事件时间线:明细页只给"当前状态 + 状态时间",没有逐条历史(故时间线里只有进场/开船/到港/当前状态
#     这几条合成事件)。
