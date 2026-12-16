"""赫伯罗特 Hapag-Lloyd 船期适配器 —— 按「船名 + 航次」查挂靠港(浏览器桥)。

═══════════════════════════════════════════════════════════════════════════
为什么必须用浏览器:官网(www.hapag-lloyd.cn,同域 .com 会 302 过来)**全站** Cloudflare
  Managed Challenge —— 实测连首页/公司页都 403+挑战,纯 HTTP(含各种指纹)拿不到任何页面,
  所以复用项目既有的真实 Chrome 桥(见 tracktool/browser.py)。

页面与机制(实测 2026-09-25):
  · 入口:/en/online-business/track/vessel-tracker-solution.html(Vessel Tracker,匿名可用)
  · 它是 JSF 表单 + **ExtJS 2.2.1** 组合框:
      - 可见输入框 id=ext-gen118;真正提交的是隐藏域 schedules_vessel_tracing_f:hl16;
      - 船列表在该 combo 的 **store** 里(实测 936 条),字段 value/text/col,
        value 就是提交值(如 AMSTERDAM EXPRESS→"33"、ROTTERDAM EXPRESS→"717");
      - 按钮:hl22=Show feeder only、hl24=Find、hl25=Clear。
  · 查询 = JSF 回发,**结果 HTML 就在 POST 响应体里**(页面 DOM 不刷新,踩过陷阱 #11):
      POST /en/online-business/track/vessel-tracker-solution.html?_a=schedules_vessel_tracing
      body: schedules_vessel_tracing_f:hl16=<value>&schedules_vessel_tracing_f:hl24=Find
            &schedules_vessel_tracing_f_SUBMIT=1&autoScroll=&javax.faces.ViewState=<页面里的>
  · 响应里两张关键表:
      航次表:Voyage No. | Internal Voyage No. | Service | Departure | Arrival | Transit Time
              实测 ROTTERDAM EXPRESS → 630E/682296/NE2、637W/689018、644E/689016、652W/212492、706E/212491
      挂靠港表:(rowspan 空列) | Internal Voyage No. | Port | Arrival(星期/日期/时间/Status) |
                Departure(星期/日期/时间/Status) | Omit
        解析要点:数据行前导空列数量不定(rowspan 造成),要先剥掉前导空单元格,
                  再按"6 位内部航次号"识别分组行;Status 取值 Actual / Estimated Arrival|Departure
                  → 映射成「实际/预计」;页面注明 **加粗行 = 最新靠泊港**。
  · **交叉验证**:提单 HLCUTST260000003 的跟踪给 ROTTERDAM EXPRESS、ETA 2026-09-25 00:37(上海),
    船期表里 SHANGHAI 那行正是 2026-09-25 00:37 Actual Arrival ✓
  · 用户看到的是 Voyage No.(630E 这种),表里按 Internal Voyage No. 分组 → 适配器内部做映射。
═══════════════════════════════════════════════════════════════════════════
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from ..browser import BrowserSession
from ..models import PortCall, ScheduleStatus, VesselRef, VoyageRecord
from .base import BaseScheduleAdapter, NoSuchVessel, NoSuchVoyage, ScheduleError

_TRACKER = "https://www.hapag-lloyd.cn/en/online-business/track/vessel-tracker-solution.html"
_POSTBACK_PATH = "/en/online-business/track/vessel-tracker-solution.html?_a=schedules_vessel_tracing"
_PORT = 9402                                   # 与提单查询(9401)分开,避免两个浏览器桥抢端口
_PROFILE = Path(__file__).resolve().parent.parent.parent / ".browser_profile_hl_sched"
_CACHE = Path(__file__).resolve().parent.parent.parent / "output" / "hapag_schedule_vessels.json"

# ---- 页面内 JS ----
_STORE_JS = r"""(() => {
  const all = (typeof Ext !== 'undefined' && Ext.ComponentMgr) ? Ext.ComponentMgr.all.items : {};
  let combo = null;
  Object.keys(all).forEach(k => {
    const c = all[k];
    if (!combo && c.store && c.displayField && c.hiddenName) combo = c;
  });
  if (!combo) return null;
  return {hidden: combo.hiddenName || '', total: combo.store.getCount(),
          items: combo.store.getRange().map(r => ({v: String(r.data.value ?? ''),
                                                   t: String(r.data.text || '')}))};
})()"""

_READY_JS = """(() => {
  // ⚠️ 踩过的坑(2026-10 复测):原来这里还接受"页面文本含 mainline/feeder"或"有 Find 按钮"就绪,
  //    但文案/按钮是服务端直出的,**ExtJS 的 combo store 还没初始化**,于是 _read_store 立刻读到空
  //    → 误报"页面结构可能已改版"。现在只认"combo store 真的可取"这一个条件。
  if (typeof Ext === 'undefined' || !Ext.ComponentMgr) return 0;
  const all = Ext.ComponentMgr.all.items;
  return Object.keys(all).some(k => {
    const c = all[k];
    try { return !!(c && c.store && c.displayField && c.hiddenName && c.store.getCount() > 0); }
    catch (e) { return false; }
  }) ? 1 : 0;
})()"""

_POSTBACK_JS = r"""(async () => {
  const vs = (document.getElementById('javax.faces.ViewState')||{}).value || '';
  const params = new URLSearchParams();
  params.set('schedules_vessel_tracing_f:hl16', %s);
  params.set('autoScroll', '');
  params.set('schedules_vessel_tracing_f_SUBMIT', '1');
  params.set('javax.faces.ViewState', vs);
  params.set('schedules_vessel_tracing_f:hl24', 'Find');
  const resp = await fetch(%s, {method: 'POST',
    headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'},
    body: params.toString()});
  const text = await resp.text();
  return JSON.stringify({status: resp.status, html: text});
})()"""

_TAG_RE = re.compile(r"<[^>]+>")
_ORIGIN_RE = re.compile(r"Orig|Departure", re.I)
_INTERNAL_RE = re.compile(r"^\d{4,8}$")
_STATUS_CN = {"actual": "实际", "estimated": "预计"}


def _txt(raw: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", raw or "")).strip()


def _rows(table_html: str) -> list[list[str]]:
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table_html, re.S | re.I):
        cells = [_txt(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S | re.I)]
        if any(cells):
            out.append(cells)
    return out


def _row_cells(row_html: str) -> tuple[list[str], bool]:
    """一行的单元格文本 + 是否含加粗单元格(class="strong" = 最新靠泊港)。

    踩过的坑:.官网"加粗"不是 <b>/<strong> 标签,而是 `class="strong"`(语义藏在样式里)。
    """
    tds = re.findall(r"<td[^>]*>.*?</td>", row_html, re.S | re.I)
    texts = [_txt(td) for td in tds]
    strong = any('class="strong"' in td for td in tds)
    return texts, strong


def _tables(html: str) -> list[str]:
    return re.findall(r"<table[^>]*>.*?</table>", html, re.S | re.I)


def parse_voyages(html: str) -> list[dict]:
    """航次表:Voyage No. | Internal Voyage No. | Service | Departure | Arrival | Transit Time。"""
    for t in _tables(html):
        rows = _rows(t)
        if not rows:
            continue
        head = [c for c in rows[0] if c]
        if "Voyage No." in head and "Internal Voyage No." in head and "Service" in head:
            idx = {name: rows[0].index(name) for name in head if name in rows[0]}
            out = []
            for r in rows[1:]:
                if len(r) < len(rows[0]):
                    r = [""] * (len(rows[0]) - len(r)) + r    # 补齐前导空列
                if not any(r):
                    continue
                out.append({
                    "voyage": r[idx["Voyage No."]], "internal": r[idx["Internal Voyage No."]],
                    "service": r[idx["Service"]],
                    "pol": r[idx.get("Departure", 0)] if "Departure" in idx else "",
                    "pod": r[idx.get("Arrival", 0)] if "Arrival" in idx else "",
                    "transit": r[idx["Transit Time"]] if "Transit Time" in idx else "",
                })
            return [v for v in out if v["voyage"] or v["internal"]]
    return []


def _status_cn(raw: str) -> str:
    low = (raw or "").lower()
    for k, v in _STATUS_CN.items():
        if k in low:
            return v
    return ""


def parse_port_calls(html: str) -> list[dict]:
    """挂靠港表 → 行字典(已处理 rowspan 前导空列、内部航次号分组、加粗=最新靠泊)。"""
    for t in _tables(html):
        rows = _rows(t)
        if not rows:
            continue
        head = rows[0]
        if "Port" in head and "Internal Voyage No." in head and any("Status" in h for h in head):
            out: list[dict] = []
            cur_internal = ""
            raw_rows = re.findall(r"<tr[^>]*>.*?</tr>", t, re.S | re.I)
            for row_html in raw_rows[1:]:
                row, latest = _row_cells(row_html)
                while row and not row[0]:                 # 剥掉 rowspan/单选列造成的空单元格
                    row = row[1:]
                if len(row) < 6:
                    continue
                if _INTERNAL_RE.match(row[0]):            # 分组首行带内部航次号(rowspan 单元格)
                    cur_internal = row[0]
                    row = row[1:]
                if len(row) < 8:
                    continue
                out.append({
                    "internal": cur_internal,
                    "port": row[0],
                    "arr_day": row[1], "arr_date": row[2], "arr_time": row[3],
                    "arr_status": row[4] if len(row) > 4 else "",
                    "dep_day": row[5] if len(row) > 5 else "",
                    "dep_date": row[6] if len(row) > 6 else "",
                    "dep_time": row[7] if len(row) > 7 else "",
                    "dep_status": row[8] if len(row) > 8 else "",
                    "omit": row[9] if len(row) > 9 else "",
                    "latest": latest,
                })
            return out
    return []


class HapagScheduleAdapter(BaseScheduleAdapter):
    key = "hapag_lloyd"
    display_name = "赫伯罗特 Hapag-Lloyd 船期(浏览器桥)"
    uses_browser = True
    home_url = _TRACKER
    help_text = (
        "按「船名 + 航次」查赫伯罗特船期(航次如 630E;留空则取该船船期表里的第一个航次)。\n"
        "官网有 Cloudflare 防护,必须通过浏览器桥:首次查询会自动打开一个 Chrome 窗口(约 5~20 秒),请勿关闭。\n"
        "船名要写全(如 ROTTERDAM EXPRESS)——热身后补全会用本地缓存;缓存为空时直接输入完整船名即可。"
    )
    example_vessel = "ROTTERDAM EXPRESS"
    example_voyage = ""                # ⚠️ 航次(630E…)会随时间前进:留空=取船期表第一个航次,永远可用
    voyage_hint = "如 630E;留空=第一个航次"
    request_timeout = 90.0

    # ---------------------------------------------------------------- 会话
    def create_session(self) -> BrowserSession:
        return BrowserSession(port=_PORT, profile_dir=_PROFILE, no_proxy=self.browser_no_proxy())

    # ---------------------------------------------------------------- 选船
    def _read_store(self, session: BrowserSession) -> list[VesselRef]:
        """读船名 Combo 的 store;页面还没初始化好时返回 [](由调用方轮询重试)。"""
        data = session.js(_STORE_JS)
        if not isinstance(data, dict):
            return []
        items = [VesselRef(code=str(x.get("v", "")), name=str(x.get("t", "")))
                 for x in (data.get("items") or []) if str(x.get("t", "")).strip()]
        if items:
            self._write_cache(items)
        return items

    @staticmethod
    def _write_cache(items: list[VesselRef]) -> None:
        try:
            _CACHE.parent.mkdir(parents=True, exist_ok=True)
            _CACHE.write_text(json.dumps([v.name for v in items], ensure_ascii=False),
                              encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _read_cache() -> list[VesselRef]:
        try:
            names = json.loads(_CACHE.read_text(encoding="utf-8"))
        except Exception:                                 # noqa: BLE001
            return []
        return [VesselRef(name=str(n)) for n in names if str(n).strip()]

    def suggest(self, text: str) -> list[VesselRef]:
        """自动补全走本地缓存(浏览器型数据源绝不能因为敲键就拉起 Chrome)。"""
        q = self.normalize_vessel(text)
        if len(q) < 2:
            return []
        cached = self._read_cache()
        if not cached:
            return []
        starts = [v for v in cached if v.name.upper().startswith(q)]
        inner = [v for v in cached if q in v.name.upper() and v not in starts]
        return (starts + inner)[:30]

    def search_vessels(self, text: str, session: BrowserSession) -> list[VesselRef]:
        """有会话时按真实 store 过滤(需要页面已在 Vessel Tracker)。"""
        q = self.normalize_vessel(text)
        items = self._read_store(session)
        starts = [v for v in items if v.name.upper().startswith(q)]
        inner = [v for v in items if q in v.name.upper() and v not in starts]
        return (starts + inner)[:30]

    @staticmethod
    def _pick(items: list[VesselRef], vessel: str) -> tuple[VesselRef | None, list[str]]:
        want = re.sub(r"\s+", " ", (vessel or "").strip()).upper()
        exact = [v for v in items if v.name.upper() == want]
        if exact:
            return exact[0], []
        near = [v for v in items if want and (want in v.name.upper() or v.name.upper() in want)]
        if near:
            return near[0], [v.name for v in near[1:6]]
        return None, []

    # ---------------------------------------------------------------- 查船期
    def query_voyage(self, vessel: str, voyage: str, session: BrowserSession) -> VoyageRecord:
        if not session.navigate(_TRACKER, challenge_timeout=self.request_timeout):
            raise ScheduleError("官网安全校验(Cloudflare)未通过,请重试")
        for _ in range(24):                               # 等 ExtJS 的 combo store 初始化完成
            if session.js(_READY_JS):
                break
            time.sleep(1)
        items: list[VesselRef] = []
        for _ in range(5):                                # 兜底:再轮询几次,防止一次读空
            items = self._read_store(session)
            if items:
                break
            time.sleep(1)
        if not items:
            raise ScheduleError("读不到官网的船名列表(Combo store):页面可能未加载完或结构改版")
        ref, others = self._pick(items, vessel)
        if ref is None:
            raise NoSuchVessel(
                f"官网船期库里没有「{vessel}」(共 {len(items)} 条船名);"
                f"请写成官网的完整船名,例如 {self.example_vessel}")
        html = self._postback(session, ref.code)
        return self.build_record(vessel, voyage, ref, html, extra_matches=others)

    def _postback(self, session: BrowserSession, value: str) -> str:
        raw = session.js(_POSTBACK_JS % (json.dumps(value), json.dumps(_POSTBACK_PATH)))
        try:
            data = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:
            data = {}
        if not data.get("html"):
            raise ScheduleError("船期查询未获得响应(回发失败,可能需重试)")
        if int(data.get("status", 0)) != 200:
            raise ScheduleError(f"船期查询返回 HTTP {data.get('status')}")
        return str(data["html"])

    # ---------------------------------------------------------------- 组装
    def build_record(self, vessel: str, voyage: str, ref: VesselRef, html: str,
                     extra_matches: list[str] | None = None) -> VoyageRecord:
        """把回发响应组装成 VoyageRecord(纯函数,便于离线回归)。"""
        voyages = parse_voyages(html)
        calls = parse_port_calls(html)
        if not voyages and not calls:
            raise NoSuchVoyage(f"{ref} 没有船期数据(官网返回的页面里没有航次表)")
        want = self.normalize_voyage(voyage)
        avail = [v["voyage"] or v["internal"] for v in voyages]
        if want:
            pick = next((v for v in voyages
                         if v["voyage"].upper() == want or v["internal"].upper() == want), None)
            if pick is None and not calls:
                raise NoSuchVoyage(
                    f"{ref.name} 的船期表里没有航次「{voyage}」;"
                    f"可查航次:{'、'.join(x for x in avail if x) or '无'}")
        else:
            pick = voyages[0] if voyages else None
        # 航次号没匹配上,但港次表里有数据(官网航次表偶有缺行)→ 仍按"该航次"过滤港次
        internal = pick["internal"] if pick else (want if any(c["internal"] == want for c in calls) else "")
        if want and pick is None and internal != want:
            raise NoSuchVoyage(
                f"{ref.name} 的船期表里没有航次「{voyage}」;"
                f"可查航次:{'、'.join(x for x in avail if x) or '无'}")
        rows = [c for c in calls if not internal or c["internal"] == internal]
        if not rows:
            raise NoSuchVoyage(f"{ref.name} 航次「{voyage or (pick or {}).get('voyage', '')}」下没有挂靠港数据")

        rec = VoyageRecord(
            query_vessel=self.normalize_vessel(vessel),
            query_voyage=voyage,
            status=ScheduleStatus.OK,
            vessel_name=ref.name,
            # 注意:官网 combo 的 value 只是"船列表序号"(会随官网列表变动),不是船代码 → 不写入结果
            vessel_code="",
            service=(pick or {}).get("service", ""),
            voyage_no=(pick or {}).get("voyage", "") or want or internal,
            available_voyages=[x for x in avail if x],
            detail_url=self.detail_url(),
        )
        for i, c in enumerate(rows, start=1):
            rec.port_calls.append(PortCall(
                seq=i,
                port_name=c["port"],
                arrival=self._dt(c["arr_date"], c["arr_time"], c["arr_status"]),
                departure=self._dt(c["dep_date"], c["dep_time"], c["dep_status"]),
                voyage_no=rec.voyage_no,
                remark="最新靠泊" if c.get("latest") else "",
            ))
        bits = [f"航次 {rec.voyage_no}" + (f"({rec.service})" if rec.service else "")]
        if not want:
            bits.append("未指定航次,已取船期表第一个航次")
        bits.append(f"挂靠 {len(rec.port_calls)} 个港次")
        if rec.available_voyages:
            bits.append("可查航次 " + "/".join(rec.available_voyages))
        if rec.port_calls:
            bits.append(f"首港 {rec.port_calls[0].port_name} {rec.port_calls[0].arrival}".strip())
            bits.append(f"末港 {rec.port_calls[-1].port_name} {rec.port_calls[-1].arrival}".strip())
        if extra_matches:
            bits.append("相近船名:" + "、".join(extra_matches))
        rec.message = " · ".join(x for x in bits if x)
        return rec

    @staticmethod
    def _dt(date_s: str, time_s: str, status: str) -> str:
        val = f"{date_s} {time_s}".strip()
        if not val:
            return ""
        cn = _status_cn(status)
        return f"{val} ({cn})" if cn else val

    def detail_url(self, vessel: str = "", voyage: str = "") -> str:
        # 该页靠回发选船,没有可深链的 URL;直接给入口页
        return _TRACKER


# ------------------------------------------------------------------ 备注
# 未确认项(不推测):
#   · 页面注明"加粗行 = 最新靠泊港",但实测响应 HTML 里该行 `<b>` 标记不稳定
#     (整表 <b> 判定不可靠),故 PortCall.remark 暂不填 —— 需要精确判断应改为逐行判定;
#   · 其它按钮未接入:"Show feeder only"(hl22,支线船过滤)、"Vessel Details"、"Terminal" 弹窗;
#   · 航次表里 Transit Time 为负(如 -3)的含义官网未说明,故未写入结果;
#   · combo 的 value 是"列表序号",会随官网船列表变动而失效 —— 所以每次查询都重新读 store,
#     绝不缓存 value。
