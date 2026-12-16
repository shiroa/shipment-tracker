"""赫伯罗特 Hapag-Lloyd 适配器(浏览器桥,支持 提单号 与 箱号)。

为什么用浏览器:官网 `/en/online-business/**` 启用了 Cloudflare 安全校验,
纯 HTTP 请求无法取得可用页面;程序通过本机 Chrome 打开官网,由页面完成校验后再读取结果。

查询通路(均为匿名,无需登录):
· 提单号 → 箱号:POST 到 track-by-booking-solution.html 的 JSF 回发,响应 HTML 里含箱号列表
    (页面按 ?blno= 预填,回发需带 ViewState 与表单字段)
· 箱号 → 到港信息:GET track-by-container-solution.html?container=<箱号>,服务端直出移动明细

实测样例:
  HLCUTST260000003 → GESU0000001 → 预计到港 2026-09-22 13:00 上海(ROTTERDAM EXPRESS 630E)
  HLCUTST260000004 → SEGU0000001 → 已到港   2026-09-16 06:58 上海(GDANSK EXPRESS 629E)
  HLCUTST260000005 → MCDU0000001 → 已到港   2026-09-16 06:58 上海(GDANSK EXPRESS 629E)
"""
from __future__ import annotations

import json
import re
import time

from bs4 import BeautifulSoup

from ..browser import BrowserSession
from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import AdapterError, BaseAdapter, NotFoundError

_BOOKING = "https://www.hapag-lloyd.cn/en/online-business/track/track-by-booking-solution.html"
_CONTAINER = "https://www.hapag-lloyd.cn/en/online-business/track/track-by-container-solution.html"

_CNTR_RE = re.compile(r"^[A-Z]{4}\d{7}$")
_BL_RE = re.compile(r"^HLCU[A-Z][A-Z0-9]{4,}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# 运输终态事件(原始状态词小写):实测货已交付/空箱已还后,官网会**撤下**到港与卸船明细,
# 页面只剩这些终态行(踩过陷阱 #15)—— 此时不能报"暂无到港记录"就算完,要说明"运输已完成"。
_TERMINAL_LABELS = {"gate in empty", "empty return", "delivered", "gate out full"}

# 状态文本 → 中文标签(注意站点有时用过去式:Vessel arrived)
_LABELS = {
    "gate out empty": "提空箱出场",
    "gate in empty": "空箱进场",
    "gate out": "出场",
    "gate in": "进场",
    "arrival in": "到港(码头)",
    "loaded": "装船",
    "vessel departed": "开船",
    "vessel arrival": "到港",
    "vessel arrived": "到港",
    "discharged": "卸船",
    "discharge": "卸船",
    "empty return": "还空箱",
    "gate out full": "重箱出场",
    "delivered": "已交付",
}

# 就绪判据(踩过的坑:标题一到位就回发,ViewState 还是空的)
# 提单号页:<body> 里的 JSF 隐藏域 javax.faces.ViewState 有值,才说明表单真正可回发。
_BOOKING_READY_JS = """(() => {
  if (document.readyState === 'loading') return false;
  const vs = document.getElementById('javax.faces.ViewState');
  return !!(vs && vs.value && vs.value.length);
})()"""

# 箱号页:服务端直出。要么出现"Place of Activity"明细表,要么出现官网的 "not found" 提示。
# 两者都没有 = 页面还没下载完(不是查无此箱),不能当 NOT_FOUND 处理。
_CONTAINER_READY_JS = """(() => {
  if (document.readyState === 'loading' || !document.body) return false;
  const t = document.body.innerText || '';
  if (/not found|no data|no information/i.test(t)) return true;
  return Array.from(document.querySelectorAll('table'))
      .some(tb => /place of activity/i.test(tb.textContent || ''));
})()"""

# 官网自己的通用错误页(HTTP 仍是 200):页面没就绪或服务端临时异常时会出现,
# ⚠️ 它不等于"查无此单"——当成 NOT_FOUND 会让用户以为单号填错了。
_SITE_ERROR_MARKERS = (
    "unexpected problem occured",
    "unexpected problem occurred",
)

# 在页面内重放"提单号查询"的 JSF 回发,直接取回结果 HTML
_POSTBACK_JS = r"""(async () => {
  const vs = (document.getElementById('javax.faces.ViewState')||{}).value || '';
  const params = new URLSearchParams();
  params.set('tracing_by_booking_f:hl12', '');
  params.set('tracing_by_booking_f:hl16', %s);
  params.set('autoScroll', '');
  params.set('hl27', '0');
  params.set('tracing_by_booking_f_SUBMIT', '1');
  params.set('javax.faces.ViewState', vs);
  params.set('tracing_by_booking_f:hl18', 'Find');
  params.set('olb_dl_provided_ts', String(Date.now()));
  const resp = await fetch(location.pathname + '?_a=tracing_by_booking', {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'},
      body: params.toString()
  });
  const text = await resp.text();
  return JSON.stringify({status: resp.status, html: text});
})()"""


class HapagLloydBrowserAdapter(BaseAdapter):
    key = "hapag_lloyd"
    display_name = "赫伯罗特 Hapag-Lloyd(浏览器桥)"
    id_label = "提单号 或 集装箱号"
    home_url = _BOOKING
    help_text = (
        "支持① 提单号(如 HLCUTST260000004)——程序自动查出其箱号再取到港信息;"
        "② 集装箱号(如 GESU0000001)。\n"
        "首次查询会自动打开一个 Chrome 窗口用于通过官网安全校验(约 5~20 秒),查询期间请不要关闭它。"
    )
    example_id = "HLCUTST260000004"
    request_timeout = 90.0
    uses_browser = True   # 依赖本机浏览器,混合查询时走串行车道

    def normalize_input(self, raw: str) -> str:
        return re.sub(r"[\s\-]", "", raw or "").upper()

    def create_session(self) -> BrowserSession:
        return BrowserSession(port=9401, no_proxy=self.browser_no_proxy())

    # ================= 主流程 =================
    def query_one(self, sid: str, session) -> TrackRecord:
        sid = self.normalize_input(sid)
        if _CNTR_RE.match(sid):
            return self._query_by_container(session, sid, query_id=sid)
        if _BL_RE.match(sid):
            return self._query_by_bl(session, sid)
        raise AdapterError(
            "单号格式无法识别:请提供赫伯罗特提单号(如 HLCUTST260000004)"
            "或集装箱号(4 字母+7 数字,如 GESU0000001)"
        )

    # ---------- 提单号 → 箱号 → 到港信息 ----------
    @staticmethod
    def _is_site_error(html: str) -> bool:
        """官网是否回了那张通用『Error』页(HTTP 200,但不是查询结果)。"""
        low = (html or "").lower()
        return any(m in low for m in _SITE_ERROR_MARKERS)

    def _bl_postback(self, session, bl: str, attempts: int = 2) -> str:
        """回发"按提单号查询",返回结果页 HTML。

        这里同时处理两个坑:
        1) 页面未就绪 ⇒ `javax.faces.ViewState` 为空 ⇒ 官网回 HTTP 200 + 「Error: An unexpected
           problem occured」。**这不是"查无此单"**,必须重试;当成 NOT_FOUND 会让用户以为单号填错
           (2026-10-31 实测 HLCUTST260000002 就是这个假故障:半截页面失败,等表单就绪后正常)。
        2) 官网维护窗口/真抽风时也是这张 Error 页 —— 同样重试,重试仍失败就报明确的"官网异常"。
        真正的"查无此单"是另一张页面:正常结果页 + 0 个箱号(没有 Error 字样)。
        """
        last_status = None
        for i in range(attempts):
            ok = session.navigate(f"{_BOOKING}?blno={bl}", challenge_timeout=self.request_timeout,
                                  ready_js=_BOOKING_READY_JS)
            if not ok:
                if i == attempts - 1:
                    raise AdapterError("官网安全校验(Cloudflare)未通过,或查询表单未就绪,请重试")
                continue
            raw = session.js(_POSTBACK_JS % json.dumps(bl))
            try:
                data = json.loads(raw) if isinstance(raw, str) else {}
            except Exception:
                data = {}
            status = data.get("status")
            html = data.get("html") or ""
            last_status = status
            if html and status in (200, 206) and not self._is_site_error(html):
                return html
            time.sleep(1.0)
        raise AdapterError(
            f"赫伯罗特官网返回了「Error」错误页(HTTP {last_status}):多为页面未就绪或官网"
            f"临时异常,请稍后重试"
        )

    def _query_by_bl(self, session, bl: str) -> TrackRecord:
        # 第 1 步:提单号查箱号(等 JSF 表单就绪后再回发,见 _bl_postback)
        resp_html = self._bl_postback(session, bl)
        containers = self._extract_container_list(resp_html)
        if not containers:
            raise NotFoundError(
                f"提单号 {bl} 未查询到集装箱(可能单号有误、或该票未在官网公开跟踪)"
            )

        # 第 2 步:逐个箱号取到港信息
        rec = TrackRecord(query_id=bl, source_key=self.key)
        rec.message = f"提单号命中 {len(containers)} 个箱号"
        best: TrackRecord | None = None
        fallback: TrackRecord | None = None       # 没有"到港"的箱(如已进终态),仍要沿用它的结论
        for cntr in containers:
            if not session.navigate(f"{_CONTAINER}?container={cntr}",
                                    challenge_timeout=self.request_timeout,
                                    ready_js=_CONTAINER_READY_JS):
                continue
            try:
                part = self._parse_container_page(session.html(), cntr)
            except NotFoundError:
                continue
            # 事件/箱信息标注所属箱号
            for e in part.events:
                e.reference = (e.reference + " " if e.reference else "") + f"[{cntr}]"
            rec.containers.extend(part.containers)
            rec.events.extend(part.events)
            fallback = part
            if part.eta and (best is None or (best.eta_scheduled and not part.eta_scheduled)):
                best = part                      # 优先取"已实际到港"的那条
        if best is None:
            if fallback is not None:
                # 该箱没有到港数据(官网撤下 / 尚未到港)→ 沿用它的状态与说明,别丢成一句"未取到"
                rec.status = fallback.status
                rec.vessel_voyage = fallback.vessel_voyage
                rec.pol, rec.etd = fallback.pol, fallback.etd
                rec.message = (rec.message + "; " if rec.message else "") + (fallback.message or "")
                return rec
            if rec.containers:
                rec.status = TrackStatus.NO_ARRIVAL
                rec.message += "; 未取到到港信息"
                return rec
            raise NotFoundError("未能取到该提单号下集装箱的跟踪信息")

        # 用 best 的关键字段填充整票记录
        rec.status = best.status
        rec.vessel_voyage = best.vessel_voyage
        rec.pol, rec.etd = best.pol, best.etd
        rec.pod, rec.eta = best.pod, best.eta
        rec.eta_scheduled = best.eta_scheduled
        rec.service = best.service
        rec.message = (rec.message + "; " if rec.message else "") + (best.message or "")
        return rec

    # ---------- 箱号 → 到港信息 ----------
    def _query_by_container(self, session, cntr: str, query_id: str) -> TrackRecord:
        if not session.navigate(f"{_CONTAINER}?container={cntr}",
                                challenge_timeout=self.request_timeout,
                                ready_js=_CONTAINER_READY_JS):
            raise AdapterError("官网安全校验(Cloudflare)未通过,或箱号页面未加载完整,请重试")
        return self._parse_container_page(session.html(), cntr, query_id=query_id)

    # ================= 解析 =================
    @staticmethod
    def _extract_container_list(html: str) -> list[str]:
        """从"提单号查询"结果 HTML 中解析箱号列表(列:Type | ? | Container No. | Status | Date | Place)。"""
        soup = BeautifulSoup(html, "lxml")
        out: list[str] = []
        for table in soup.find_all("table"):
            heads = [th.get_text(" ", strip=True).lower() for th in table.find_all("th")]
            if not any("container no" in h for h in heads):
                continue
            for tr in table.find_all("tr"):
                texts = [re.sub(r"\s+", " ", td.get_text(" ", strip=True)).strip()
                         for td in tr.find_all("td", recursive=False)]
                for t in texts:
                    m = re.search(r"\b([A-Z]{4})\s*(\d{7})\b", t)
                    if m:
                        cntr = f"{m.group(1)}{m.group(2)}"
                        if cntr not in out:
                            out.append(cntr)
                        break
        return out

    def _parse_container_page(self, html: str, cntr: str, query_id: str | None = None) -> TrackRecord:
        soup = BeautifulSoup(html, "lxml")
        rec = TrackRecord(query_id=query_id or cntr, source_key=self.key)

        # 箱信息
        info: dict[str, str] = {}
        for lab in soup.find_all("label"):
            key_txt = lab.get_text(" ", strip=True)
            if not key_txt or key_txt in info:
                continue
            td = lab.find_parent("td")
            val_td = td.find_next_sibling("td") if td else None
            if val_td:
                val = re.sub(r"\s+", " ", val_td.get_text(" ", strip=True)).strip()
                if val:
                    info[key_txt] = val
        ctype = info.get("Type", "")
        note = " / ".join(x for x in (
            info.get("Description", ""), info.get("Dimension", ""),
            f"tare {info['Tare (kg)']}kg" if info.get("Tare (kg)") else "",
            f"max payload {info['Max. Payload (kg)']}kg" if info.get("Max. Payload (kg)") else "",
        ) if x)
        rec.containers.append(ContainerInfo(number=cntr, type_size=ctype, qty=1, note=note))
        rec.service = ctype

        # 移动明细(多张同表头的表,取有效行最多的)
        def parse_rows(table):
            rows = []
            for tr in table.find_all("tr"):
                cells = tr.find_all(["td", "th"], recursive=False)
                texts = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)).strip() for c in cells]
                if len(texts) < 4 or not texts[0]:
                    continue
                if texts[0].lower() in ("status", "place of activity"):
                    continue
                if not _DATE_RE.match(texts[2] if len(texts) > 2 else ""):
                    continue
                rows.append((cells, texts))
            return rows

        candidates = []
        for t in soup.find_all("table"):
            heads = [th.get_text(" ", strip=True).lower() for th in t.find_all("th")]
            if not any("place of activity" in h for h in heads):
                continue
            rows = parse_rows(t)
            if rows:
                candidates.append(rows)
        movements = max(candidates, key=len) if candidates else []
        if not movements:
            body = soup.get_text(" ", strip=True)
            if re.search(r"no data|not found|no information", body, re.I):
                raise NotFoundError("该箱号在赫伯罗特无跟踪记录(或箱号不存在)")
            # 既没有移动明细、也没有官网的 "not found" 提示 ⇒ 页面没下载完/结构异常,
            # 这是**可重试**的错误,不能当"查无此箱"告诉用户(踩过的坑:假 NOT_FOUND)。
            raise AdapterError("箱号页面未加载完整(既无移动明细也无『not found』提示),请重试")

        for cells, texts in movements:
            status_raw = texts[0]
            actual = "strong" in (cells[0].get("class") or [])   # 加粗=实际,其余=计划
            label = _LABELS.get(status_raw.lower(), status_raw)
            if not actual:
                label += "(预计)"
            ref = " ".join(x for x in (
                texts[4] if len(texts) > 4 else "", texts[5] if len(texts) > 5 else "") if x)
            rec.events.append(TrackEvent(
                label=label, reference=ref, location=texts[1] if len(texts) > 1 else "",
                datetime=f"{texts[2]} {texts[3]}".strip(),
                raw_label=f"{status_raw}|{'ACT' if actual else 'EST'}",
            ))

        # 关键字段
        # ⚠️ 踩过的坑(提单 HLCUTST260000001):中转货会有**多条** "Vessel arrived" ——
        #   先到中转港(TANGER MED)、换船后再到卸货港(SHANGHAI)。原来取"第一条到港",
        #   结果把**中转港**当成了卸货港(ETA 2026-08-10 而不是 2026-10-03)。
        #   正确做法:取**最后一次**到港作为卸货港;首程船/中转港写进备注。
        def pick_all(prefix: str) -> list[TrackEvent]:
            return [e for e in rec.events if e.raw_label.lower().startswith(prefix)]

        def pick(prefix: str, last: bool = False) -> TrackEvent | None:
            evs = pick_all(prefix)
            if not evs:
                return None
            return evs[-1] if last else evs[0]

        dep = pick("vessel departed")                      # 第一程开船 = 装货港(取最早)
        arrivals = pick_all("vessel arrival") + pick_all("vessel arrived")
        arr = arrivals[-1] if arrivals else None           # 末次到港 = 卸货港
        by_discharge = False
        if arr is None:                                    # 没有到港事件时,用最后一次卸船兜底
            dis = pick("discharg", last=True)
            if dis is not None:
                arr, by_discharge = dis, True
        if dep:
            rec.pol, rec.etd = dep.location, dep.datetime
        if arr is not None:
            rec.pod, rec.eta = arr.location, arr.datetime
            rec.eta_scheduled = "(预计)" in arr.label
            rec.status = TrackStatus.OK_SCHEDULED if rec.eta_scheduled else TrackStatus.OK_ARRIVED
            rec.vessel_voyage = arr.reference or (dep.reference if dep else "")
        elif dep:
            rec.vessel_voyage = dep.reference
            rec.status = TrackStatus.NO_ARRIVAL
            rec.message = "暂无到港记录"
        else:
            rec.status = TrackStatus.NO_ARRIVAL
            rec.message = "暂无到港记录"

        extra: list[str] = []
        if len(arrivals) > 1:
            first = arrivals[0]
            if first.location and first.location != (arr.location if arr else ""):
                extra.append(f"经 {first.location} 中转")
            first_leg = pick("loaded") or dep
            if first_leg is not None and first_leg.reference:
                extra.append(f"首程 {first_leg.reference}")
        if by_discharge:
            extra.append(f"官网无到港事件,以最后一次卸船 {arr.location} {arr.datetime} 为到港参考")
        if extra:
            rec.message = (rec.message + "; " if rec.message else "") + " / ".join(extra)

        if rec.events:
            last = rec.events[-1]
            if arr is None and last.raw_label.lower().split("|")[0] in _TERMINAL_LABELS:
                rec.message = (f"运输已完成(最后动态 {last.label} @ {last.location} {last.datetime}),"
                               f"官网已不显示到港明细")
            else:
                rec.message = (rec.message + "; " if rec.message else "") + \
                    f"最新动态: {last.label} @ {last.location} {last.datetime}"
        return rec
