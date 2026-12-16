"""现代商船 HMM(Hyundai Merchant Marine)适配器 —— 浏览器桥。

════════════════════════════════════════════════════════════════════════════
号码归属:HDMU 前缀 = 现代商船 HMM
  依据 1:Traqo 船司库标注 "HDMU Carrier SCAC code" = Hyundai Merchant Marine;
  依据 2:提单前缀资料「现代 代码:HMM … 提单格式:HDMUQSSA+7位数」;
  依据 3:另一份资料「现代商船(HYUNDAI) HDMUNXAY 加上七位阿拉伯数字」;
  依据 4(决定性):把号码投入 HMM 官网公开 Track & Trace,返回真实轨迹。
  结构:HDMU(承运人码) + MEXA(单据系列/机构码) + 8 位流水;官网把该单据显示为
        "TEST00000003"(即 HDMU 是 SCAC 前缀,后面才是单据号本体)。
════════════════════════════════════════════════════════════════════════════
为什么用浏览器桥(而不是像中远/地中海/达飞那样纯 HTTP):
  `www.hmm21.com` 由 **腾讯 EdgeOne** 边缘防护,纯 HTTP 请求(含浏览器头)首页即返回
  "Access Denied"(响应头 `Server: TencentEdgeOne`)。程序通过本机 Chrome 打开官网,
  由页面完成校验后再读取结果;若页面要求验证,请在浏览器窗口中完成。

查询通路(实测可用,免登录、免账号):
  1) 先访问中文首页 `/company.do?lang=zh` —— 让 EdgeOne 校验通过并建立会话;
  2) `GET /e-service/search/index.do?query=<单号>` —— 这会转到 Track & Trace 结果页
     (注:页面上遗留的 `TrackNTrace.do?blNo=` 已是废弃入口,直接 GET 只会返回空表单);
  3) 结果页为服务端渲染 HTML,含四张关键表:
       表0 Shipment History : Date | Time | Location | Status Description | Mode
       表1 航程概览          : Location / Terminal / Vessel / Arrival(ETB) / Departure
                              × Origin | Loading Port | T/S Port | Discharging Port | Destination
       表3 箱信息            : No.|Container No.|…|Type/Size|Weight|…|Seal No.|…|CNTR Status
       表5 分段船名航次       : Vessel/Voyage | Route | Loading Port | Departure | Discharging Port | Arrival
  支持以**提单号 / 箱号 / 订舱号 / P/O 号**查询(官网首页四选一,这里统一用 query=)。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from bs4 import BeautifulSoup

from ..browser import BrowserSession
from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import AdapterError, BaseAdapter, NotFoundError, ParseError

_PAGE = "https://www.hmm21.com/company.do?lang=zh"
_SEARCH = "https://www.hmm21.com/e-service/search/index.do?query={sid}"
_SEP_RE = re.compile(r"[\s\-_.]")
_CNTR_RE = re.compile(r"^[A-Z]{4}\d{7}$")
_DT_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})")
# 结果页出现的标志(用于等待渲染完成)
# 注意:事件表与"航程概览表"是分先后渲染的,只等前者会拿到没有装卸港/ETA 的半成品页面,
#      故必须等两个标志都出现(实测差约 2~6 秒)。
_MARK_HISTORY = "Status Description"
_MARK_ROUTE = "Discharging Port"
# 第三个布局:货还没开船时,官网只给「订舱摘要 + Estimated Movement」这 3 张表,
# 没有 Status Description / Discharging Port。实测 HDMUTEST00000001(ETD 2026-11-18)。
# 不认这个标志 → 等 45 秒 → 报"结果页未出现跟踪数据"或"查无此单"(用户看到的就是"查不到")。
_MARK_BOOKING = "Estimated Movement"
_NOT_FOUND_HINTS = ("no data", "not found", "no result", "조회된", "없습니다", "没有")

# 站点 Status Description → 中文(子串匹配,先具体后笼统)
_LABEL_MAP = (
    ("export empty container release", "提空箱(出口放箱)"),
    ("export truck gate in", "出口重箱进场"),
    ("vessel loading at pol", "装船(装货港)"),
    ("vessel departure from pol", "开船(装货港)"),
    ("vessel arrival at t/s", "到港(中转港)"),
    ("vessel berthing at t/s", "靠泊(中转港)"),
    ("vessel discharged at t/s", "卸船(中转港)"),
    ("vessel loading at t/s", "装船(中转港)"),
    ("vessel departure from t/s", "开船(中转港)"),
    ("truck gate in to t/s", "拖车进场(中转港)"),
    ("truck gate out from t/s", "拖车出场(中转港)"),
    ("vessel arrival at pod", "到港(卸货港)"),
    ("vessel berthing at pod", "靠泊(卸货港)"),
    ("vessel discharged at pod", "卸船(卸货港)"),
    ("vessel departure from pod", "离港(卸货港)"),
    ("import truck gate out", "进口提箱出场"),
    ("import empty container return", "还空箱"),
    ("empty container return", "还空箱"),
    ("arrival at destination", "到达目的地"),
    ("vessel loading", "装船"),
    ("vessel departure", "开船"),
    ("vessel arrival", "到港"),
    ("vessel discharged", "卸船"),
)
# 视为"已到港"的状态(发生在卸货港/目的地)
_ARRIVED_KEYS = ("discharged at pod", "arrival at pod", "arrival at destination",
                 "import truck gate out", "empty container return")


def _txt(node) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()


def _norm_dt(raw: str) -> str:
    m = _DT_RE.search(raw or "")
    return f"{m.group(1)} {m.group(2)}" if m else (raw or "").strip()


def _label_cn(desc: str) -> str:
    low = (desc or "").strip().lower()
    for key, cn in _LABEL_MAP:
        if key in low:
            return cn
    return (desc or "").strip() or "事件"


class HmmAdapter(BaseAdapter):
    key = "hmm"
    display_name = "现代商船 HMM(浏览器桥)"
    id_label = "提单号 / 箱号 / 订舱号"
    home_url = _PAGE
    help_text = (
        "支持 HMM(现代商船)的**提单号**(如 HDMUTEST00000003)、**箱号**、**订舱号**、**P/O 号**。\n"
        "官网有腾讯 EdgeOne 边缘防护,首次查询会自动打开一个 Chrome 窗口完成校验(约 10~15 秒),\n"
        "之后同一批次内复用该窗口。"
    )
    example_id = "HDMUTEST00000003"
    id_pattern_hint = r"^HDMU[A-Z0-9]{6,16}$"
    request_timeout = 60.0
    uses_browser = True   # 依赖本机浏览器,混合查询时走串行车道

    _profile = Path(__file__).resolve().parent.parent.parent / ".browser_profile_hmm"
    _session_kwargs = {"port": 9409, "profile_dir": str(_profile), "headful": True}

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
        # 1) 预热:打开官网完成校验并建立会话
        #    批次内第二票起浏览器已经在该站,再导航一次纯属白等(实测省 5~7 秒/票)。
        try:
            here = str(session.js("location.href") or "")
        except Exception:                       # noqa: BLE001
            here = ""
        if "hmm21.com" not in here:
            session.goto(_PAGE, ready_timeout=45)
        # 2) 查询
        if not session.goto(_SEARCH.format(sid=sid), ready_timeout=45):
            raise AdapterError("打开 HMM 追踪页超时(请检查网络或 EdgeOne 是否拦截)")
        html = self._wait_result(session, sid)
        return self._parse(html, sid)

    def _wait_result(self, session: BrowserSession, sid: str) -> str:
        """等结果页渲染完成。

        事件表(Status Description)先出现,航程概览表(Discharging Port)约 2~6 秒后才渲染,
        只等前者会得到缺装卸港/ETA 的半成品,故两者都等到才返回;
        若航程表长时间不来,则退化为"只要事件表"并返回(不因此报错)。
        """
        t0 = time.time()
        deadline = t0 + 45
        html = ""
        history_at = 0.0
        empty_since = 0.0
        while time.time() < deadline:
            time.sleep(2)
            try:
                html = session.html() or ""
            except Exception:                       # noqa: BLE001 - 页面切换瞬间
                continue
            if _MARK_BOOKING in html:              # 订舱摘要页(还没开船)—— 已是完整结果
                time.sleep(1)
                try:
                    return session.html() or html
                except Exception:               # noqa: BLE001
                    return html
            if _MARK_HISTORY in html:
                if not history_at:
                    history_at = time.time()
                if _MARK_ROUTE in html:
                    time.sleep(2)                   # 再等一拍,确保箱表/分段表也渲染完
                    try:
                        return session.html() or html
                    except Exception:               # noqa: BLE001
                        return html
                if time.time() - history_at > 20:   # 航程表迟迟不来 → 用现有内容
                    return html
            # 真·查无此单:官网不跳结果页,URL 停在 search/index.do 且页面上没有任何表格。
            # 早收工(实测以前要白等满 45 秒才报"查不到")。
            try:
                url_now = str(session.js("location.href") or "")
                n_tables = int(session.js("document.querySelectorAll('table').length") or 0)
            except Exception:                       # noqa: BLE001
                url_now, n_tables = "", 0
            if "/search/index.do" in url_now and n_tables == 0:
                if not empty_since:
                    empty_since = time.time()
                elif time.time() - empty_since > 6:
                    break
            else:
                empty_since = 0.0
        if html and (_MARK_HISTORY in html or _MARK_BOOKING in html):
            return html
        low = (html or "").lower()
        if any(h in low for h in _NOT_FOUND_HINTS):
            raise NotFoundError(f"官网无此单号记录: {sid}")
        if html and not BeautifulSoup(html, "lxml").find_all("table"):
            # 结果页一张表都没有 = 官网没匹配到任何单据(不是解析失败)
            raise NotFoundError(f"官网无此单号记录: {sid}")
        if html:
            raise ParseError("HMM 结果页未出现跟踪数据(可能单号不存在,或站点改版)")
        raise AdapterError("未能获取 HMM 结果页内容")

    # ---------------------------------------------------------------- 解析
    def _parse(self, html: str, sid: str) -> TrackRecord:
        soup = BeautifulSoup(html, "lxml")
        tables = soup.find_all("table")
        if not tables:
            raise NotFoundError(f"官网无此单号记录: {sid}")

        events = self._events(tables)
        route = self._route(tables)
        containers = self._containers(tables, html)
        legs = self._legs(tables)
        cntr_summary = self._container_summary(tables)

        if not events and not route and not containers:
            # 第三种布局:还没开船的票,官网只给「订舱摘要 + Estimated Movement」
            booking = self._booking_info(tables)
            if booking is not None:
                return self._from_booking(booking, sid)
            raise NotFoundError(f"官网无此单号记录: {sid}")

        arrived = any(k in (e.raw_label or "").lower() for e in events for k in _ARRIVED_KEYS)

        eta = route.get("eta", "")
        etd = route.get("etd", "")
        if not eta:
            eta = next((e.datetime for e in events if "到达目的地" in e.label), "")
        if not etd:
            etd = next((e.datetime for e in events if "开船(装货港)" in e.label), "")

        status = (TrackStatus.OK_ARRIVED if arrived else
                  TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)

        pol = route.get("pol", "")
        pod = route.get("pod", "")
        terminal = route.get("pod_terminal", "")
        vessels = [v for v in (l["vessel"] for l in legs) if v]
        services = [l["route"] for l in legs if l["route"]]
        if not vessels:                              # 退化:从事件里取船名航次
            vessels = []
            for e in reversed(events):
                if e.reference and not vessels:
                    vessels = [e.reference]

        notes = []
        if len(containers) > 1:
            notes.append(f"{len(containers)} 箱")
        if cntr_summary:
            notes.append(f"箱型 {cntr_summary}")
        if route.get("dest_arrival") and route["dest_arrival"] != eta:
            notes.append(f"到达目的地 {route['dest_arrival']}")
        if containers and containers[0].note:
            notes.append(containers[0].note)
        notes.append("已到港" if arrived else "在途")

        return TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=status,
            message=" · ".join(notes),
            vessel_voyage=" → ".join(vessels),
            service=" / ".join(services),
            pol=pol,
            pol_terminal=route.get("pol_terminal", ""),
            etd=etd,
            pod=f"{pod} / {terminal}" if pod and terminal else pod,
            pod_terminal=terminal,
            eta=eta,
            eta_scheduled=not arrived,
            containers=containers,
            events=sorted(events, key=lambda e: e.datetime or "9999"),
        )

    # ---- 订舱摘要布局(未开船的票)----
    _BOOK_HEAD = ("Booking No.", "Pre-B/L No.", "CNTR Type / Size / Qty")
    _ROUTE_HEAD = ("Place of Receipt", "Port of Loading", "Place of Discharing", "Place of Delivery")
    _EST_HEAD = ("Vessel / Voyage", "From Location", "Departure Date", "To Location", "Arrival Date")

    @staticmethod
    def _booking_info(tables) -> dict | None:
        """取「Booking Infomation + Estimated Movement」三张表(没有移动明细时的正规结果)。

        实测(2026-10-31)HDMUTEST00000001 / HDMUTEST00000002:ETD 2026-11-18,货还没走,
        官网 Track & Trace 只返回这 3 张表 —— 它们**是有效结果**,不是"查无此单",
        更不是"站点改版"。旧代码只认 Status Description 表,于是把这两票报成查不到。
        """
        book = route = est = None
        for t in tables:
            rows = t.find_all("tr")
            if len(rows) < 2:
                continue
            head = [_txt(c) for c in rows[0].find_all(["td", "th"], recursive=False)]
            data = [[_txt(c) for c in tr.find_all("td", recursive=False)] for tr in rows[1:]]
            data = [d for d in data if any(d)]
            if not data:
                continue
            if book is None and tuple(head[:3]) == HmmAdapter._BOOK_HEAD:
                book = (head, data)
            elif route is None and tuple(head[:4]) == HmmAdapter._ROUTE_HEAD:
                route = (head, data)
            elif est is None and tuple(head[:5]) == HmmAdapter._EST_HEAD:
                est = (head, data)
        if not (book or route or est):
            return None
        return {"book": book, "route": route, "est": est}

    def _from_booking(self, bk: dict, sid: str) -> TrackRecord:
        """把订舱摘要页组装成标准记录(预计到港,箱型只给"DC40:1"这种汇总)。"""
        def pick(tbl, *names) -> str:
            if not tbl:
                return ""
            head, rows = tbl
            idx = {n: i for i, n in enumerate(head) if n}
            for nm in names:
                i = idx.get(nm)
                if i is not None and rows:
                    for r in rows:
                        if i < len(r) and r[i]:
                            return r[i]
            return ""

        booking_no = pick(bk["book"], "Booking No.", "Pre-B/L No.")
        cntr_desc = pick(bk["book"], "CNTR Type / Size / Qty")
        shipper = pick(bk["book"], "Booking Shipper Name")
        receipt = pick(bk["route"], "Place of Receipt")
        delivery = pick(bk["route"], "Place of Delivery")
        pol = pick(bk["route"], "Port of Loading", "Place of Receipt")
        pod = pick(bk["route"], "Place of Discharing", "Place of Delivery")
        vessel = pick(bk["est"], "Vessel / Voyage")
        etd = _norm_dt(pick(bk["est"], "Departure Date"))
        eta = _norm_dt(pick(bk["est"], "Arrival Date"))
        pol = pol or pick(bk["est"], "From Location")
        pod = pod or pick(bk["est"], "To Location")

        events: list[TrackEvent] = []
        if etd:
            events.append(TrackEvent(label="开船(装货港)", reference=vessel,
                                     location=pol, datetime=etd,
                                     raw_label="Estimated Movement|EST"))
        if eta:
            events.append(TrackEvent(label="到港(卸货港)", reference=vessel,
                                     location=pod, datetime=eta,
                                     raw_label="Estimated Movement|EST"))

        notes = ["官网仅订舱信息(尚未开船,无移动明细)"]
        if booking_no:
            notes.append(f"订舱号 {booking_no}")
        if cntr_desc:
            notes.append(f"箱型 {cntr_desc}")
        if shipper:
            notes.append(f"shipper {shipper}")
        n_rows = len(bk["book"][1]) if bk["book"] else 0
        if n_rows > 1:
            notes.append(f"官网返回 {n_rows} 个订舱")

        return TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL,
            message=" · ".join(notes),
            vessel_voyage=vessel,
            receipt=receipt,
            pol=pol,
            etd=etd,
            pod=pod,
            eta=eta,
            delivery=delivery,
            eta_scheduled=bool(eta),
            containers=[],
            events=events,
        )

    # ---- 表0:事件历史 ----
    @staticmethod
    def _events(tables) -> list[TrackEvent]:
        out: list[TrackEvent] = []
        for t in tables:
            rows = t.find_all("tr")
            if not rows:
                continue
            head = [_txt(c) for c in rows[0].find_all(["td", "th"], recursive=False)]
            if head[:4] != ["Date", "Time", "Location", "Status Description"]:
                continue
            for tr in rows[1:]:
                tds = tr.find_all("td", recursive=False)
                if len(tds) < 5:
                    continue                  # 跳过 "Display Previous Moves" 等单格行
                cells = [_txt(c) for c in tds]
                desc = cells[3]
                out.append(TrackEvent(
                    label=_label_cn(desc),
                    reference=cells[4],       # Mode 列:船名航次 或 Truck
                    location=cells[2],
                    datetime=_norm_dt(f"{cells[0]} {cells[1]}"),
                    raw_label=desc,
                ))
            break
        return out

    # ---- 表1:航程概览 ----
    @staticmethod
    def _route(tables) -> dict:
        res: dict = {}
        for t in tables:
            rows = t.find_all("tr")
            if len(rows) < 4:
                continue
            head = [_txt(c) for c in rows[0].find_all(["td", "th"], recursive=False)]
            if "Origin" not in head or "Destination" not in head:
                continue
            cols = {name: i for i, name in enumerate(head) if name}
            data: dict[str, list[str]] = {}
            for tr in rows[1:]:
                # ⚠️ 行标签(Location/Terminal/Vessel/Arrival(ETB)/Departure)在 <th> 里,
                #    只取 <td> 会让 cells[0] 变成第一个数据列、按标签取值全部落空(踩过)。
                cells = [_txt(c) for c in tr.find_all(["td", "th"], recursive=False)]
                if not cells or not cells[0]:
                    continue
                data[cells[0]] = cells
            loc = data.get("Location", [])
            term = data.get("Terminal", [])
            dep = data.get("Departure", [])
            arr = data.get("Arrival(ETB)", [])

            def pick(row, name):
                i = cols.get(name)
                return row[i] if row and i is not None and i < len(row) else ""

            res["pol"] = pick(loc, "Loading Port") or pick(loc, "Origin")
            res["pod"] = pick(loc, "Discharging Port") or pick(loc, "Destination")
            res["pol_terminal"] = pick(term, "Loading Port")
            res["pod_terminal"] = pick(term, "Discharging Port") or pick(term, "Destination")
            res["etd"] = _norm_dt(pick(dep, "Loading Port") or pick(dep, "Origin"))
            res["eta"] = _norm_dt(pick(arr, "Discharging Port") or pick(arr, "Destination"))
            res["dest_arrival"] = _norm_dt(pick(arr, "Destination"))
            break
        return res

    # ---- 表5:分段船名航次 ----
    @staticmethod
    def _legs(tables) -> list[dict]:
        out: list[dict] = []
        for t in tables:
            rows = t.find_all("tr")
            if not rows:
                continue
            head = [_txt(c) for c in rows[0].find_all(["td", "th"], recursive=False)]
            if head[:2] != ["Vessel / Voyage", "Route"]:
                continue
            for tr in rows[1:]:
                cells = [_txt(c) for c in tr.find_all("td", recursive=False)]
                if len(cells) >= 2 and cells[0]:
                    out.append({"vessel": cells[0], "route": cells[1]})
            break
        return out

    # ---- 表3:箱信息 ----
    @staticmethod
    def _containers(tables, html: str) -> list[ContainerInfo]:
        out: list[ContainerInfo] = []
        for t in tables:
            rows = t.find_all("tr")
            if not rows:
                continue
            head = [_txt(c) for c in rows[0].find_all(["td", "th"], recursive=False)]
            if "Container No." not in head:
                continue
            idx = {name: i for i, name in enumerate(head) if name}

            def cell(cells, name):
                i = idx.get(name)
                return cells[i] if i is not None and i < len(cells) else ""

            for tr in rows[1:]:
                cells = [_txt(c) for c in tr.find_all("td", recursive=False)]
                if len(cells) < 2:
                    continue
                num = cell(cells, "Container No.")
                if not _CNTR_RE.match(num):
                    continue
                bits = [b for b in (cell(cells, "CNTR Status"),
                                    f"毛重 {cell(cells, 'Weight')}" if cell(cells, "Weight") else "",
                                    f"封号 {cell(cells, 'Seal No.')}" if cell(cells, "Seal No.") else "")
                        if b]
                out.append(ContainerInfo(
                    number=num,
                    type_size=cell(cells, "Type / Size"),
                    coc_soc=cell(cells, "Cargo Type"),
                    note=" · ".join(bits),
                ))
            break
        if not out:                                  # 兜底:全文找箱号
            for num in dict.fromkeys(re.findall(r"\b([A-Z]{4}\d{7})\b", html)):
                out.append(ContainerInfo(number=num))
        return out

    @staticmethod
    def _container_summary(tables) -> str:
        """箱型汇总行(如 DC4H:1)—— 来自 id=cntrInfoTitleTable。"""
        for t in tables:
            if (t.get("id") or "") == "cntrInfoTitleTable":
                cells = [_txt(c) for c in t.find_all(["td", "th"])]
                if len(cells) >= 2:
                    return cells[1]
        return ""
