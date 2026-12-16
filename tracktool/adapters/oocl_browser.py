"""东方海外 OOCL 适配器 —— **人工在环浏览器桥**(human-in-the-loop)。

════════════════════════════════════════════════════════════════════════════
为什么是这个形态
════════════════════════════════════════════════════════════════════════════
OOCL 官网公开追踪页已改为「控制塔 + CargoSmart 滑块验证码」,数据接口
`/scct/scct_customer/public/moc-cargo-tracking/summary` 服务端硬校验
`X-CT-Captcha`(实测带合法 ticket 仍返回 403 captchaToken is required)。
我们**不做验证码破解**,改用合规形态:

    程序负责:打开真实 Chrome → 直达该单号的查询页 → 等你手工滑一次 → 读取页面结果 → 归一成 TrackRecord
    你负责  :在弹出的 Chrome 窗口里完成那一次滑块验证(首次;同一会话内通常无需重复)

这样验证是**真人真实完成**的,程序只做"导航 + 读页面",不伪造任何验证结果。

════════════════════════════════════════════════════════════════════════════
首次运行会发生什么
════════════════════════════════════════════════════════════════════════════
1. 弹出 Chrome 窗口并自动跳到该单号的追踪页;
2. 页面要求滑块验证 —— **请在窗口里手动完成**;
3. 通过后页面会自动展示该单号的追踪结果,程序随即读取并把结果填进表格;
4. 如果程序没能正确识别字段,它会把**页面全文 / HTML / 拦截到的接口响应**写到
   `output/oocl_debug_<单号>.txt|html`,把这个文件发我,我按真实 DOM 校准解析器。

等待时长默认 300 秒,可用环境变量 `TRACKTOOL_OOCL_WAIT`(秒)调整。
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

from ..browser import BrowserSession
from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import AdapterError, BaseAdapter, NotFoundError, ParseError

# 已实测的深链入口:服务端 302 → 控制塔并带上 ticket,落地即自动跑该单号查询
_ENTRY = ("https://www.oocl.com/Pages/ExpressLink.aspx"
          "?eltype=ct&businessType={bt}&businessNumber={num}&language=zh")
# 站点自己的中文文案字典(用于"标签→取值"的通用抽取,避免硬编码 DOM 结构)
_DICT_PATH = "/scct/scct_customer/public/lang/dict?locale=zh"

_CNTR_RE = re.compile(r"^[A-Z]{4}\d{6,7}$")
_BL_RE = re.compile(r"^OOLU\d{9,12}$")

# 卡在验证码页的判据
_CAPTCHA_HINTS = ("please slide", "slide to verify", "拖动滑块", "按住滑块", "滑动验证",
                  "请完成验证", "human verification")
# 页面已出结果的判据(箱号 / 日期 / 关键词,任一即可)
_RESULT_HINTS = ("船名", "航次", "vessel", "voyage", "预计到港", "eta", "arrival",
                 "container", "集装箱")
_NOT_FOUND_HINTS = ("no record", "not found", "no data", "查无", "未找到", "无此",
                    "找不到", "invalid")

# 站点文案字典里的标签 → 我们模型里的字段(命中即取相邻行的值)
_FIELD_LABELS = {
    "status": ("最新干线船eta", "到港状态", "货物状态", "状态", "status"),
    "eta": ("最新干线船eta", "预计到港", "到港时间", "eta", "arrival"),
    "etd": ("预计开船", "开船时间", "离港时间", "etd", "departure"),
    "vessel": ("出港船名航次", "入港船名航次", "船名航次", "船名/航次", "vessel"),
    "pol": ("装货港", "起运港", "装港", "port of loading", "pol"),
    "pod": ("卸货港", "目的港", "卸港", "port of discharge", "pod"),
    "booking": ("订舱号", "订舱号码", "booking"),
}

_DATE_RE = re.compile(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?")
_CNTR_TEXT_RE = re.compile(r"\b([A-Z]{4}\d{7})\b")
_VV_RE = re.compile(r"([A-Z][A-Z0-9 \-\.]{3,40}?)\s*[/ ]\s*(\d{2,4}[A-Z]?)\b")


def _dump_dir() -> Path:
    d = Path(__file__).resolve().parent.parent.parent / "output"
    d.mkdir(parents=True, exist_ok=True)
    return d


class OoclBrowserAdapter(BaseAdapter):
    key = "oocl"
    display_name = "东方海外 OOCL(浏览器桥·需人工过验证码)"
    id_label = "提单号 / 箱号"
    home_url = "https://www.oocl.com/schi/ourservices/eservices/cargotracking/Pages/cargotracking.aspx"
    help_text = (
        "本数据源通过**真实 Chrome 窗口**查询:首次会弹出窗口,请手动完成一次滑块验证,\n"
        "之后程序自动读取结果。支持提单号(如 OOLU0000000000)与箱号。\n"
        "若解析不到字段,程序会把页面快照写到 output/oocl_debug_*.txt,可发回以校准。"
    )
    example_id = "OOLU0000000000"
    id_pattern_hint = r"^OOLU\d{9,12}$"
    warmup_url = ""
    request_timeout = 60.0
    uses_browser = True   # 依赖本机浏览器,混合查询时走串行车道

    # 同批次共用一个浏览器会话(验证过一次即可继续查后面的单号)
    # 独立 profile:OOCL 的验证态/登录 cookie 与赫伯罗特互不干扰,且可复用(下次免重复验证)
    _profile = Path(__file__).resolve().parent.parent.parent / ".browser_profile_oocl"
    _session_kwargs = {"port": 9405, "profile_dir": str(_profile), "headful": True}

    def create_session(self) -> BrowserSession:
        return BrowserSession(no_proxy=self.browser_no_proxy(), **self._session_kwargs)

    # ---------------------------------------------------------------- 查询
    def query_one(self, sid: str, session: BrowserSession) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not sid:
            raise AdapterError("单号为空")
        if _CNTR_RE.match(sid):
            bt = "containerNumber"
        elif _BL_RE.match(sid):
            bt = "blNumber"
        else:
            bt = "bookingNumber"
        url = _ENTRY.format(bt=bt, num=quote(sid))

        # 拦截接口响应:即使页面 DOM 变了,也能拿到结构化数据用于校准
        session.add_init_script(_INTERCEPTOR_JS)

        if not session.goto(url, ready_timeout=60):
            raise AdapterError("打开 OOCL 追踪页超时(请检查网络/是否被重定向)")
        time.sleep(3)

        text, waited = self._wait_for_result(session, sid)
        # 页面文本总是留一份(小、便于排障);HTML/接口响应体积大,仅失败或显式要求时才落盘
        self._write_text(sid, url, text)
        full_dump = (not waited) or os.environ.get("TRACKTOOL_OOCL_DUMP") == "1"
        captured = self._read_captured(session)

        low = text.lower()
        if any(h in low for h in _NOT_FOUND_HINTS) and not _CNTR_TEXT_RE.search(text):
            self._write_full(sid, session.html() or "", captured)
            raise NotFoundError(f"官网无此单号记录: {sid}")
        if not waited:
            self._write_full(sid, session.html() or "", captured)
            raise AdapterError(
                f"等待人工完成验证码超时(等了 {int(self._human_timeout())} 秒)。"
                f"请在弹出的 Chrome 窗口里完成滑块验证后重试;页面快照已存 output/oocl_debug_{sid}.txt"
            )

        rec = self._parse(text, sid, captured)
        if rec is None:
            self._write_full(sid, session.html() or "", captured)
            raise ParseError(
                f"已打开结果页但没能识别出字段(可能是页面改版)。"
                f"请把 output/oocl_debug_{sid}.txt 发来校准解析器"
            )
        if full_dump:
            self._write_full(sid, session.html() or "", captured)
        return rec

    # ---------------------------------------------------------------- 等待
    @staticmethod
    def _human_timeout() -> float:
        try:
            return float(os.environ.get("TRACKTOOL_OOCL_WAIT", "300"))
        except ValueError:
            return 300.0

    def _wait_for_result(self, session: BrowserSession, sid: str) -> tuple[str, bool]:
        """轮询页面:出现结果文本即返回;期间持续等待人工过验证码。"""
        deadline = time.time() + self._human_timeout()
        last_note = 0.0
        while time.time() < deadline:
            time.sleep(2.5)
            try:
                text = session.text() or ""
            except Exception:  # noqa: BLE001 - 页面切换瞬间可能取不到
                continue
            low = text.lower()
            has_ctr = bool(_CNTR_TEXT_RE.search(text))
            has_eta = bool(_DATE_RE.search(text))
            looks_result = has_ctr and (has_eta or any(h in low for h in _RESULT_HINTS))
            if any(h in low for h in _NOT_FOUND_HINTS) and not has_ctr:
                return text, True
            if looks_result:
                return text, True
            if time.time() - last_note > 30:
                last_note = time.time()
                hint = "等待你在 Chrome 窗口完成滑块验证…" if any(
                    h in low for h in _CAPTCHA_HINTS) else "等待页面出结果…"
                print(f"  [OOCL] {sid}: {hint}(已等 {int(self._human_timeout() - (deadline - time.time()))}s)",
                      flush=True)
        return (session.text() or "", False)

    @staticmethod
    def _read_captured(session: BrowserSession) -> list:
        try:
            raw = session.js("JSON.stringify(window.__oocl_cap||[])")
            return json.loads(raw or "[]")
        except Exception:  # noqa: BLE001
            return []

    @staticmethod
    def _write_text(sid: str, url: str, text: str) -> None:
        try:
            head = [f"URL: {url}", f"时间: {time.strftime('%Y-%m-%d %H:%M:%S')}", "=" * 70, ""]
            (_dump_dir() / f"oocl_debug_{sid}.txt").write_text(
                "\n".join(head) + text, encoding="utf-8")
        except Exception:  # noqa: BLE001 - 调试落盘失败不影响查询
            pass

    @staticmethod
    def _write_full(sid: str, html: str, captured: list) -> None:
        """只在解析失败/超时,或显式设 TRACKTOOL_OOCL_DUMP=1 时,才写大文件。"""
        try:
            d = _dump_dir()
            (d / f"oocl_debug_{sid}.html").write_text(html, encoding="utf-8")
            if captured:
                (d / f"oocl_debug_{sid}.json").write_text(
                    json.dumps(captured, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    # ---------------------------------------------------------------- 解析
    def _parse(self, text: str, sid: str, captured: list):
        """优先用拦截到的接口响应(结构化);退化到「标签→相邻行取值」+ 正则。"""
        from_api = self._parse_captured(captured, sid)
        if from_api is not None:
            return from_api
        return self._parse_text(text, sid)

    @staticmethod
    def _parse_captured(captured: list, sid: str):
        """从页面自己发出的接口响应里取数据(结构最可靠)。"""
        for item in captured or []:
            body = item.get("r")
            if not isinstance(body, str) or len(body) < 40:
                continue
            try:
                j = json.loads(body)
            except ValueError:
                continue
            content = j
            if isinstance(j, dict):
                content = j.get("result") or j.get("data") or j
            if not isinstance(content, dict):
                continue
            # 命中 CargoSmart/SCCT 的字段特征才认
            if not any(k in content for k in ("BLSVVD", "containerDetail", "shipmentSummary",
                                              "transportStatus", "vesselVoyage")):
                continue
            rec = _from_cs_json(content, sid)
            if rec is not None:
                return rec
        return None

    def _parse_text(self, text: str, sid: str):
        """按官网实际 DOM 文本抽取(结构已用真实页面快照校准,见模块顶部说明)。

        真实页面关键片段(示例):
            货物跟踪 : 提单号  0000000000
            Nhava Sheva            ← 起运港
            Shanghai               ← 目的港
            20GP * 1               ← 箱型 × 数量
            B/L Ready              ← 提单状态
            订舱 0000000000(Confirmed)
            当前运输节点 / 中转
            USSAMA BHUM / 014E     ← 第 1 程船名航次
            HMM INTEGRAL / 003E    ← 第 2 程(中转后)
            Nhava Sheva
            ATA: 16 Aug 2026 02:28 IST
            ATD: 18 Aug 2026 14:13 IST
            Singapore
            ATA: 07 Sep 2026 16:59 SGT
            ETD: 25 Sep 2026 11:00 SGT
            Shanghai
            ETA: 27 Sep 2026 22:30 CST
            Cargo Available: 28 Sep 2026 06:30 CST
            集装箱号 : CSNU0000001
        """
        lines = [ln.strip() for ln in (text or "").splitlines()]
        lines = [ln for ln in lines if ln]
        if not lines:
            return None

        pol, etd, pod, eta, arrived = _scan_ports(lines)
        vessels = _scan_vessels(lines)
        containers = _scan_containers(lines, text or "")
        events = _scan_events(lines)
        notes = _scan_notes(lines)

        if not (containers or eta or vessels):
            return None

        status = (TrackStatus.OK_ARRIVED if arrived else
                  TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)
        events.sort(key=lambda e: e.datetime or "9999")

        return TrackRecord(
            query_id=sid, source_key=self.key, source_name=self.display_name,
            status=status,
            message=" · ".join(notes) or "来源:官网页面(浏览器桥读取)",
            vessel_voyage=" → ".join(vessels),
            service="",
            pol=pol,
            etd=etd,
            pod=pod,
            eta=eta,
            eta_scheduled=not arrived,
            containers=containers,
            events=events,
        )


# ---------------------------------------------------------------- 页面内注入
_INTERCEPTOR_JS = r"""
(() => {
  if (window.__ooclCapInstalled) return;
  window.__ooclCapInstalled = 1;
  window.__oocl_cap = [];
  const keep = (u) => !/\.(png|jpg|jpeg|gif|svg|css|woff2?|ico|ttf)(\?|$)/i.test(String(u));
  const push = (rec) => { if (keep(rec.u) && window.__oocl_cap.length < 80) window.__oocl_cap.push(rec); };
  const of = window.fetch;
  window.fetch = async function(...a) {
    const url = (typeof a[0] === 'string') ? a[0] : (a[0] && a[0].url);
    const rec = {t:'fetch', m:(a[1]&&a[1].method)||'GET', u:String(url),
                 b:(a[1]&&a[1].body)?String(a[1].body).slice(0,2000):null, r:null};
    push(rec);
    try {
      const resp = await of.apply(this, a);
      const c = resp.clone();
      c.text().then(t => rec.r = t.slice(0, 200000)).catch(()=>{});
      return resp;
    } catch(e) { rec.err = String(e); throw e; }
  };
  const oo = XMLHttpRequest.prototype.open, osend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(m,u){ this.__m=m; this.__u=u; return oo.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function(b){
    const rec = {t:'xhr', m:this.__m, u:String(this.__u), b:b?String(b).slice(0,2000):null, r:null};
    push(rec);
    this.addEventListener('load', () => { try { rec.r = String(this.responseText).slice(0,200000); } catch(e){} });
    return osend.apply(this, arguments);
  };
})()
"""


# ---------------------------------------------------------------- 文本抽取工具
_MON = {m: i for i, m in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}
_DATE_SITE_RE = re.compile(
    r"(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4})(?:\s+(\d{1,2}):(\d{2}))?\s*([A-Z]{2,4})?")
_DT_LINE_RE = re.compile(r"^(ATA|ATD|ETA|ETD|CY|Cargo Available)\s*[:：]\s*(.+)$")
_VESSEL_LINE_RE = re.compile(r"^([A-Z][A-Z0-9\.\'\- ]{3,38}?)\s*/\s*(\d{2,4}\s?[A-Z]?)$")
_CNTR_LINE_RE = re.compile(r"集装箱号\s*[:：]\s*([A-Z]{4}\d{7})")
_SIZETYPE_RE = re.compile(r"^(\d{2}[A-Z]{2})\s*[*×]\s*(\d+)$")
_EVENT_WORDS = ("还空箱", "提空箱", "卸货", "装船", "到港", "开船", "提箱", "进场", "出场",
                "放货", "交付", "中转", "进港", "离港", "空箱返回", "重箱进场")
# 航次/服务代码(如 CIX2‑UBH‑014 E、WAF1‑HIT‑003 E),不是地点,抽取时要排除
_SVVD_RE = re.compile(r"^[A-Z0-9]{3,6}[\-‑][A-Z]{2,5}[\-‑][A-Z0-9 ]{1,8}$")
_SKIP_LINES = {"展开", "位置", "摘要", "滞期费与滞箱费", "当前运输节点", "集装箱列表",
               "按集装箱号码筛选", "最新动态", "提单信息", "订舱"}


def _norm_dt(raw: str) -> tuple[str, str]:
    """'27 Sep 2026 22:30 CST' → ('2026-09-27 22:30', 'CST');也兼容 2026-09-27 形式。"""
    s = (raw or "").strip()
    m = _DATE_SITE_RE.search(s)
    if m:
        d, mon, y, hh, mm, tz = m.groups()
        idx = _MON.get(mon.title(), 0)
        if idx:
            out = f"{y}-{idx:02d}-{int(d):02d}" + (f" {int(hh):02d}:{mm}" if hh else "")
            return out, (tz or "")
        return s, (tz or "")
    m2 = re.search(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:\s+\d{1,2}:\d{2})?", s)
    return (m2.group(0) if m2 else s), ""


def _scan_ports(lines: list[str]):
    """返回 (起运港, 开船时间, 目的港, 到港时间, 是否已到港)。

    页面结构是「港口名 → ATA/ATD/ETA/ETD 行」,故港名取日期行的**上一行**。
    开船取起运港的 ATD(实际)否则 ETD;到港取目的港的 ETA(预计),有 ATA 则视为已到港。
    """
    pol = pod = etd = eta = ""
    arrived = False
    last_port = ""
    entries = []
    for i, ln in enumerate(lines):
        dtm = _DT_LINE_RE.match(ln)
        if dtm:
            kind, raw = dtm.group(1), dtm.group(2)
            when, tz = _norm_dt(raw)
            label = f"{when} {tz}".strip()
            port = last_port
            entries.append((kind, port, label))
            continue
        if (ln not in _SKIP_LINES and len(ln) <= 40
                and re.match(r"^[A-Za-z][A-Za-z\s,'\.\-()/]+$", ln)
                and not _VESSEL_LINE_RE.match(ln)):
            last_port = ln.strip()

    for kind, port, label in entries:
        if kind in ("ATD", "ETD") and not etd:
            etd, pol = label, (port or pol)
        elif kind == "ATA" and not pol:
            pol = port or pol
    for kind, port, label in reversed(entries):
        if kind == "ETA":
            eta, pod = label, (port or pod)
            break
        if kind == "ATA":
            eta, pod, arrived = label, (port or pod), True
            break
    for kind, port, label in entries:              # 目的港 ATA 也代表已到港
        if kind == "ATA" and port and port == pod:
            arrived = True
    return pol, etd, pod, eta, arrived


def _scan_vessels(lines: list[str]) -> list[str]:
    """收集所有「船名 / 航次」行(中转会有多条),按出现顺序去重。"""
    out = []
    for ln in lines:
        m = _VESSEL_LINE_RE.match(ln)
        if m:
            v = f"{m.group(1).strip()} / {m.group(2).strip()}"
            if v not in out:
                out.append(v)
    return out[:4]


def _scan_containers(lines: list[str], text: str) -> list[ContainerInfo]:
    """箱号来自「集装箱号 : XXXX0000001」;箱型优先取摘要里的 '20GP * 1'。"""
    sizes = [m.group(1) for m in (_SIZETYPE_RE.match(x) for x in lines) if m]
    nums, out = [], []
    for m in _CNTR_LINE_RE.finditer(text):
        if m.group(1) not in nums:
            nums.append(m.group(1))
    if not nums:                                    # 兜底:全文找箱号
        for m in _CNTR_TEXT_RE.finditer(text):
            if m.group(1) not in nums:
                nums.append(m.group(1))
    for i, n in enumerate(nums):
        size = sizes[i] if i < len(sizes) else (sizes[0] if len(nums) == 1 and sizes else "")
        out.append(ContainerInfo(number=n, type_size=size))
    return out


def _scan_events(lines: list[str]) -> list[TrackEvent]:
    """事件名(独立成行)→ 在其后到**下一个事件名之前**取第一个日期与第一个像地点的行。

    注意:必须在下个事件名处截断,否则会把后面事件的日期错记到本事件上
    (实测:还空箱/提空箱本身无时间,曾误取到"卸货"的 09 Sep 22:18)。
    """
    events: list[TrackEvent] = []
    for i, ln in enumerate(lines):
        if ln not in _EVENT_WORDS:
            continue
        when = loc = ""
        for nxt in lines[i + 1: i + 8]:
            if nxt in _EVENT_WORDS:          # 进入下一个事件的区块 → 停止
                break
            if not when and _DATE_SITE_RE.search(nxt):
                when, tz = _norm_dt(nxt)
                if tz:
                    when = f"{when} {tz}"
                continue
            if (not loc and nxt not in _SKIP_LINES and not _DATE_SITE_RE.search(nxt)
                    and len(nxt) > 3 and not _DT_LINE_RE.match(nxt)
                    and not _VESSEL_LINE_RE.match(nxt) and not _SVVD_RE.match(nxt)):
                loc = nxt
        if ln == "中转":                     # "中转"是节点类型而非地点事件,
            loc = ""                         # 实测其后紧跟的是起运港设施,填进去会误导
        events.append(TrackEvent(label=ln, reference="", location=loc,
                                 datetime=when, raw_label=ln))
    return events


def _scan_notes(lines: list[str]) -> list[str]:
    """备注:B/L 状态、订舱、箱型×数量、目的港可提货时间、正本提单状态。"""
    notes = []
    for ln in lines:
        if re.match(r"^(B/L\s+\w+|Sea Waybill|Original|Telex Released)", ln, re.I):
            notes.append(ln)
        elif _SIZETYPE_RE.match(ln):
            notes.append(f"箱型 {ln}")
        elif "Cargo Available" in ln:
            when, tz = _norm_dt(ln.split(":", 1)[-1])
            notes.append(f"目的港可提货 {when} {tz}".strip())
        elif re.match(r"^\d{9,12}\((Confirmed|Cancel|Declined)\)", ln, re.I):
            notes.append(f"订舱 {ln}")
    for i, ln in enumerate(lines):                  # 正本提单收取状态
        if ln == "承运人已收到正本提单原件" and i + 1 < len(lines):
            when, tz = _norm_dt(lines[i + 1])
            notes.append(f"正本提单 {when} {tz}".strip())
            break
    seen, out = set(), []
    for n in notes:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out[:6]


def _from_cs_json(content: dict, sid: str):
    """把 CargoSmart 风格的结构化响应映射成 TrackRecord(与官方 API 同源,故字段一致)。"""
    if not isinstance(content, dict):
        return None
    blsvvd = content.get("BLSVVD") or {}
    vessel = str(blsvvd.get("vesselName") or "").strip()
    voyage = str(blsvvd.get("voyage") or "").strip()
    if not vessel and not content.get("containerDetail"):
        return None

    containers: list[ContainerInfo] = []
    events: list[TrackEvent] = []
    arrived = False
    eta = etd = ""
    for item in (content.get("containerDetail") or []):
        if not isinstance(item, dict):
            continue
        cn = item.get("containerNumber")
        if isinstance(cn, dict) and cn.get("containerNumber"):
            num = str(cn["containerNumber"]).strip()
            if cn.get("containerCheckDigit"):
                num += str(cn["containerCheckDigit"]).strip()
            size = (str(cn.get("CSContainerSizeType") or "").strip()
                    or str(cn.get("carrCntrSizeType") or "").strip())
            containers.append(ContainerInfo(number=num, type_size=size))
        for ev in (item.get("event") or []):
            if not isinstance(ev, dict):
                continue
            cs = ev.get("CSEvent") or {}
            code = str(cs.get("CSEventCode") or "").strip()
            ind = str(cs.get("EstActIndicator") or "").upper()
            dt = _cs_dt(ev.get("eventDT") or {})
            loc = (ev.get("Location") or {}).get("LocationName") or ""
            if not (code or dt):
                continue
            label = code.replace("_", " ") or "事件"
            if ind == "E":
                label += "(预计)"
            elif ind == "A":
                label += "(实际)"
            low = code.lower()
            if dt and ("depart" in low or "loaded" in low) and not etd:
                etd = dt
            if dt and ("arriv" in low or "discharg" in low):
                eta = eta or dt
                arrived = arrived or ind == "A"
            events.append(TrackEvent(label=label, reference="", location=str(loc),
                                     datetime=dt, raw_label=f"{ind}{code}"))
    events.sort(key=lambda e: e.datetime or "9999")

    def _place(node):
        if not isinstance(node, dict):
            return ""
        fac = (node.get("facility") or {}).get("facilityName") or ""
        port = (node.get("port") or {}).get("portName") or ""
        return "-".join(p for p in (port, fac) if p)

    legs = [x for x in (content.get("shipmentLeg") or []) if isinstance(x, dict)]
    first = legs[0] if legs else content
    last = legs[-1] if legs else content
    pol = _place(first.get("POL") or content.get("POL") or content.get("firstPOL"))
    pod = _place(last.get("POD") or content.get("POD") or content.get("lastPOD"))
    status = (TrackStatus.OK_ARRIVED if arrived else
              TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)
    return TrackRecord(
        query_id=sid, source_key="oocl", source_name="东方海外 OOCL(浏览器桥·需人工过验证码)",
        status=status, message="来源:官网页面接口(人工过验证码后读取)",
        vessel_voyage=f"{vessel} / {voyage}" if vessel and voyage else (vessel or voyage),
        service=str(blsvvd.get("service") or "").strip(),
        pol=pol, etd=etd, pod=pod, eta=eta, eta_scheduled=not arrived,
        containers=containers, events=events,
    )


def _cs_dt(dt_obj: dict) -> str:
    """CargoSmart 的 Java Date 结构 → 当地墙上时间字符串。"""
    if not isinstance(dt_obj, dict):
        return ""
    val = dt_obj.get("_value") if isinstance(dt_obj.get("_value"), dict) else dt_obj.get("GMT")
    if isinstance(val, dict) and val.get("year") is not None:
        try:
            from datetime import datetime as _dt
            return _dt(int(val["year"]) + 1900, int(val.get("month", 0)) + 1, int(val.get("date", 1)),
                       int(val.get("hours") or 0), int(val.get("minutes") or 0)).strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            pass
    ms = (val or {}).get("timeInMillis") if isinstance(val, dict) else None
    if ms:
        try:
            from datetime import datetime as _dt
            return _dt.utcfromtimestamp(int(ms) / 1000).strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError, OSError):
            pass
    return ""
