"""马士基 Maersk 适配器 —— 浏览器桥(页内 fetch 复用 SPA 自己的接口)。

════════════════════════════════════════════════════════════════════════════
号码规则(官方口径 + 实测)
  1. **提单号(B/L)= 9 位字符** —— 马士基追踪页 FAQ 原文:
     "The Bill of Lading (BL) number consists of 9 characters."
     实测样例 `900000003`(9 位数字,官网返回真实轨迹)。
  2. 箱号 = 4 位字母箱主码 + 7 位数字(FAQ 原文:"a unique number made up of
     4 letters … and 7 numbers"),如 `DRYU0000001`。
  3. 马士基 SPA 内部对"可查单号"的判定正则也印证了这一点(从 bundle 读出):
     `/^(\\d{7}|[A-Za-z\\d]{9})$/` —— 7 位数字(不带前缀的箱号)或 9 位字母数字(提单号)。
  4. 承运人代码 SCAC = **MAEU**(接口的 operator 参数即取此值)。
════════════════════════════════════════════════════════════════════════════
通过本机浏览器访问官网
  maersk.com 由 Akamai Bot Manager 保护(响应头 `Server: AkamaiGHost`),追踪数据来自
  官网 SPA 调用的接口:
      GET https://api.maersk.com/synergy/tracking/{单号}?operator=MAEU
      headers: Consumer-Key / API-Version: v2 / Akamai-BM-Telemetry
  纯 HTTP 直接请求会被拒绝(实测 403)。本适配器通过本机 Chrome 打开官网页面并读取页面内数据:
    · 默认:导航到官网追踪页,截获 SPA 自己发出的 tracking 接口响应;
    · 可选:若使用者自行把官网前端 Consumer-Key 配置到环境变量
      TRACKTOOL_MAERSK_CONSUMER_KEY(也可经 adapter.api_key 传入),则在页面上下文内
      直接 fetch 同一接口。
  项目不内置该 Consumer-Key,也不包含识别或破解验证码、伪造登录态的代码;访问官网时由
  浏览器与网站按自身策略完成校验。

性能实测(已配置 Consumer-Key 时):首次开窗 + 预热约 7 秒,之后每票约 1 秒(同一批次复用同一窗口)。
════════════════════════════════════════════════════════════════════════════
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from ..browser import BrowserSession
from ..keys import MAERSK_KEY_ENV, maersk_consumer_key
from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import (
    PROXY_DIRECT, AccessDeniedError, AdapterError, BaseAdapter, NotFoundError,
    ParseError, RateLimitError,
)

_TRACK_PAGE = "https://www.maersk.com/tracking/"
_API = "https://api.maersk.com/synergy/tracking/{sid}?operator={op}"
_OPERATOR = "MAEU"          # Maersk 的 SCAC;SPA 里 operator 取站点品牌参数 scacCode,maersk.com 默认 MAEU
# SPA bundle 里的前端 Consumer-Key 不随仓库分发;由使用者在环境变量
# TRACKTOOL_MAERSK_CONSUMER_KEY 中提供(可选;未配置时走 SPA 响应截获)。

_SEP_RE = re.compile(r"[\s\-_.]")
_CNTR_RE = re.compile(r"^[A-Z]{4}\d{7}$")
_DT_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})")

# 事件活动码 → 中文标签(对应关系取自站点自己的 i18n 文案表,非臆造:
#   containerArrival="Vessel arrival" / containerDeparture="Vessel departure" /
#   containerReturn="Empty container return" / discharg="Discharge" / load="Load" /
#   gateIn="Gate in" / gateOut="Gate out" / strippin="Container unpacking" …)
_LABELS = {
    "containerarrival": "到港",
    "arrivalvessel": "到港",
    "containerdeparture": "开船(离港)",
    "departurevessel": "离港",
    "load": "装船",
    "discharg": "卸船",
    "containerreturn": "还空箱",
    "strippin": "拆箱",
    "stuffing": "装箱",
    "customergatein": "送达客户",
    "customergateout": "自客户处提箱",
    "gateoutdelivery": "提货出场",
    "onrail": "装火车",
    "offrail": "卸火车",
    "arrivaltruck": "卡车到达",
    "departuretruck": "卡车离开",
}
# 到港类活动(取最后一程的到港作为 ETA)
_ARRIVAL_ACTS = {"containerarrival", "arrivalvessel"}
# "已在卸货港落地"的后续动作(目的地无到港事件时,用它兜底判断是否已到港)
_POST_ARRIVAL_ACTS = {"gateout", "gateoutdelivery", "customergatein", "containerreturn",
                      "strippin", "strippinempty"}


def _norm_act(raw: str) -> str:
    """活动码归一:去掉空格/连字符/下划线并转小写(GATE-IN / CUSTOMER_GATE_IN → gatein)。"""
    return re.sub(r"[^a-z0-9]", "", (raw or "").lower())


def _norm_dt(raw: str) -> str:
    m = _DT_RE.search(raw or "")
    return f"{m.group(1)} {m.group(2)}" if m else (raw or "").strip()


def _loc_text(loc: dict) -> str:
    city = (loc.get("city") or "").strip()
    cc = (loc.get("country_code") or "").strip()
    terminal = (loc.get("terminal") or "").strip()
    head = f"{city}({cc})" if city and cc else city
    return f"{head} · {terminal}" if terminal else head


def _loc_short(loc: dict) -> str:
    city = (loc.get("city") or "").strip()
    cc = (loc.get("country_code") or "").strip()
    return f"{city}({cc})" if city and cc else city


def _label(act_raw: str, stempty: bool | None) -> str:
    """把活动码翻译成中文;GATE-IN/GATE-OUT 再按 stempty 区分空箱/重箱。"""
    act = _norm_act(act_raw)
    base = _LABELS.get(act)
    if act == "gatein":
        return "还空箱进场" if stempty else "重箱进场"
    if act == "gateout":
        return "提空箱" if stempty else "提重箱出场"
    if base:
        return base
    return (act_raw or "事件").strip()


class MaerskAdapter(BaseAdapter):
    key = "maersk"
    display_name = "马士基 Maersk(浏览器桥)"
    id_label = "提单号 / 箱号"
    home_url = _TRACK_PAGE
    help_text = (
        "支持马士基提单号(9 位,如 900000003)与箱号(4 位字母 + 7 位数字,如 DRYU0000001)。\n"
        "官网有 Akamai 机器人防护,首次查询会自动打开一个 Chrome 窗口,由官网页面完成校验(约 7~15 秒),\n"
        "同一批次内复用该窗口,之后每票约 1 秒。查询期间请不要关闭该窗口。"
    )
    example_id = "900000003"
    id_pattern_hint = r"^\d{9}$"
    request_timeout = 60.0
    uses_browser = True        # 依赖本机浏览器,混合查询时走串行车道
    # 该源的 Chrome 忽略系统代理直连(实测 2026-09-21:带代理/不带代理都能通,
    # 但本机代理链路对个别船司域名不稳定,故按用户要求对马士基也走直连)。
    # 如需改回走系统代理:TRACKTOOL_PROXY_MAERSK=system
    proxy_mode = PROXY_DIRECT

    # 每个浏览器桥数据源用独立端口 + 独立 profile,避免实例互抢
    _profile = Path(__file__).resolve().parent.parent.parent / ".browser_profile_maersk"
    _session_kwargs = {"port": 9412, "profile_dir": str(_profile), "headful": True}

    def create_session(self) -> BrowserSession:
        # no_proxy=True → 启动 Chrome 时加 --no-proxy-server
        return BrowserSession(no_proxy=self.browser_no_proxy(), **self._session_kwargs)

    # ---------------------------------------------------------------- 输入
    def normalize_input(self, raw: str) -> str:
        return _SEP_RE.sub("", (raw or "").strip()).upper()

    def detail_url(self, sid: str) -> str:
        return f"https://www.maersk.com/tracking/{self.normalize_input(sid)}"

    # ---------------------------------------------------------------- 查询
    def query_one(self, sid: str, session: BrowserSession) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not sid:
            raise AdapterError("单号为空")
        try:
            payload = self._fetch_json(session, sid)
        except (NotFoundError, AdapterError, ParseError):
            raise
        except Exception as e:                       # noqa: BLE001 - 统一转成适配器异常
            raise AdapterError(f"马士基查询失败: {type(e).__name__}: {e}") from e
        return self._parse(payload, sid)

    # ---- 1) 预热:过 Akamai、等传感器脚本就绪(每批一次)----
    def _warmup(self, session: BrowserSession, force: bool = False) -> None:
        if not force and getattr(session, "_maersk_warm", False):
            return
        session._maersk_warm = False
        if not session.goto(_TRACK_PAGE, ready_timeout=45):
            raise AdapterError("打开马士基追踪页超时(请检查网络是否可达 maersk.com)")
        # ⚠️ 2026-10 实测:原来这里等 window.bmak.get_telemetry 就绪(最多 25s)。
        #    但该对象在页面上**已经不存在**(轮询 30s 仍未就绪),而紧接着的页内 fetch 照样 HTTP 200;
        #    也就是说这 25~30s 是纯浪费 —— 冷启动因此从 ~10s 变成 ~35~40s。
        #    现在只给 3s 宽限,然后直接开查;真被拦(401/403)时 _fetch_json 会重预热并退到 SPA 截获。
        grace = time.time() + 3
        while time.time() < grace:
            if session.js("!!(window.bmak && window.bmak.get_telemetry)"):
                break
            time.sleep(0.5)
        session._maersk_warm = True

    def _consumer_key(self) -> str:
        return maersk_consumer_key(self.api_key)

    # ---- 2) 页内 fetch(仅在配置了 Consumer-Key 时使用)----
    _FETCH_JS = """
(async () => {
  const url = __URL__;
  try {
    const r = await fetch(url, {headers: {
      'Accept': 'application/json',
      'Consumer-Key': '__KEY__',
      'API-Version': 'v2',
      'Akamai-BM-Telemetry': (window.bmak && window.bmak.get_telemetry) ? window.bmak.get_telemetry() : ''
    }});
    const t = await r.text();
    return {status: r.status, body: t};
  } catch (e) { return {status: -1, error: String(e)}; }
})()
"""

    def _fetch_in_page(self, session: BrowserSession, sid: str, key: str) -> dict:
        url = _API.format(sid=sid, op=_OPERATOR)
        js = self._FETCH_JS.replace("__URL__", json.dumps(url)).replace("__KEY__", json.dumps(key))
        res = session.js(js)
        return res if isinstance(res, dict) else {"status": None, "error": "页内 fetch 未返回结果"}

    # ---- 3) 兜底:让 SPA 自己发请求,我们在页面里截获它的响应体 ----
    _HOOK_JS = """
(() => {
  if (window.__maerskHook) return 1;
  window.__maerskHook = 1; window.__maerskBodies = [];
  const of = window.fetch;
  window.fetch = function () {
    const p = of.apply(this, arguments);
    try {
      const a0 = arguments[0];
      const u = (a0 && a0.url) ? a0.url : String(a0 || '');
      if (u.indexOf('/synergy/tracking/') >= 0) {
        p.then(r => { try { r.clone().text().then(t => window.__maerskBodies.push(t)); } catch (e) {} });
      }
    } catch (e) {}
    return p;
  };
  return 1;
})()
"""

    def _fetch_via_spa(self, session: BrowserSession, sid: str) -> str:
        """退化通路:导航到官网深链,截获 SPA 自己发出的 tracking 接口响应。"""
        try:
            session.add_init_script(self._HOOK_JS)
        except Exception:                            # noqa: BLE001 - 注入失败不影响主流程
            pass
        session.goto(f"https://www.maersk.com/tracking/{sid}", ready_timeout=60)
        deadline = time.time() + 30
        while time.time() < deadline:
            time.sleep(1.5)
            body = session.js("(window.__maerskBodies && window.__maerskBodies[0]) || ''")
            if body:
                return str(body)
        return ""

    def _fetch_json(self, session: BrowserSession, sid: str) -> dict:
        key = self._consumer_key()
        status = None
        res: dict = {}
        if key:
            self._warmup(session)
            res = self._fetch_in_page(session, sid, key)
            status = res.get("status")
            if status == 200 and res.get("body"):
                return self._loads(res["body"], sid)
            if status == 404:
                raise NotFoundError(self._not_found_msg(res, sid))
            if status not in (401, 403, 429, None, -1):
                raise AdapterError(f"马士基追踪接口返回异常:HTTP {status}")
            # 会话可能已过期(长时间空闲)→ 重新预热一次再试
            self._warmup(session, force=True)
            res = self._fetch_in_page(session, sid, key)
            status = res.get("status")
            if status == 200 and res.get("body"):
                return self._loads(res["body"], sid)
            if status == 404:
                raise NotFoundError(self._not_found_msg(res, sid))
            if status not in (401, 403, 429, None, -1):
                raise AdapterError(f"马士基追踪接口返回异常:HTTP {status}")
        # 未配置 Consumer-Key(或页内直连失败)→ 让官网 SPA 自己发请求并截获响应
        body = self._fetch_via_spa(session, sid)
        if body:
            return self._loads(body, sid)
        if not key:
            raise AdapterError(
                "马士基查询未能从官网页面捕获到追踪数据:请确认 Chrome 窗口已打开并可访问 maersk.com,"
                f"稍后重试;也可设置环境变量 {MAERSK_KEY_ENV} 后使用页内直连。"
            )
        hint = ("被 Akamai 风控拦截" if status in (401, 403)
                else f"页内请求失败({res.get('error') or status})")
        message = f"马士基追踪接口不可用:{hint}(HTTP {status})"
        if status == 429:
            raise RateLimitError(message)
        if status in (401, 403):
            raise AccessDeniedError(message)
        raise AdapterError(message)

    @staticmethod
    def _loads(body: str, sid: str) -> dict:
        try:
            return json.loads(body)
        except Exception as e:                       # noqa: BLE001
            raise ParseError(f"马士基接口返回的不是 JSON({sid}): {str(e)[:80]}") from e

    @staticmethod
    def _not_found_msg(res: dict, sid: str) -> str:
        body = res.get("body") or ""
        try:
            msg = (json.loads(body) or {}).get("message") or ""
        except Exception:                            # noqa: BLE001
            msg = ""
        return f"官网无此单号记录: {sid}" + (f"({msg})" if msg else "")

    # ---------------------------------------------------------------- 解析
    def _parse(self, data: dict, sid: str) -> TrackRecord:
        if not isinstance(data, dict):
            raise ParseError("马士基接口返回结构异常")
        containers_raw = data.get("containers") or []
        origin = data.get("origin") or {}
        dest = data.get("destination") or {}

        # ---- 事件时间线 ----
        # 去重口径:完全相同的"同一对象"事件只留一条 ——
        #   · 船舶级里程碑(装船/开船/到港/卸船)在多箱票里会重复,按 活动+时间+地点+船名航次 去重;
        #   · 箱级动作(进场/出场/还箱…,时间各箱不同)保留逐箱明细,reference 标出箱号,便于分辨是哪只箱。
        events: list[TrackEvent] = []
        seen: set[tuple] = set()
        legs: list[tuple[str, str]] = []             # (时间, 船名 / 航次) 去重后按时间排序
        for c in containers_raw:
            cnum = c.get("container_num") or ""
            for loc in c.get("locations") or []:
                for e in loc.get("events") or []:
                    vessel = " / ".join(x for x in (e.get("vessel_name"), e.get("voyage_num")) if x)
                    if vessel:
                        legs.append((e.get("event_time") or "", vessel))
                    key = (_norm_act(e.get("activity")), e.get("event_time"),
                           e.get("locationCode"), bool(e.get("stempty")), vessel or cnum)
                    if key in seen:
                        continue
                    seen.add(key)
                    expected = (e.get("event_time_type") or "").upper() == "EXPECTED"
                    label = _label(e.get("activity"), e.get("stempty"))
                    events.append(TrackEvent(
                        label=f"{label}(预计)" if expected else label,
                        reference=vessel or cnum or sid,
                        location=_loc_text(loc),
                        datetime=_norm_dt(e.get("event_time") or ""),
                        raw_label=str(e.get("activity") or ""),
                    ))
        events.sort(key=lambda e: e.datetime or "9999")

        # ---- 到港判定(优先"目的地城市/码头"上的到港事件)----
        eta, arrived, arrival_note = self._arrival(containers_raw, dest)
        etd = self._first_departure(containers_raw)

        if not containers_raw and not events:
            raise NotFoundError(f"官网无此单号记录: {sid}")

        status = (TrackStatus.OK_ARRIVED if arrived else
                  TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)

        # ---- 箱信息 ----
        containers: list[ContainerInfo] = []
        for c in containers_raw:
            size, ctype, iso = c.get("container_size") or "", c.get("container_type") or "", c.get("iso_code") or ""
            bits = []
            if c.get("status"):
                bits.append(f"状态 {c['status']}")
            if iso:
                bits.append(f"ISO {iso}")
            if c.get("eta_final_delivery"):
                bits.append(f"最终交付 {_norm_dt(c['eta_final_delivery'])}")
            if c.get("operator") and c.get("operator") != _OPERATOR:
                bits.append(f"承运人 {c['operator']}")
            containers.append(ContainerInfo(
                number=c.get("container_num") or "",
                type_size=f"{size}{ctype}".strip(),
                qty=1,
                note=" · ".join(bits),
            ))

        # ---- 船名航次(按时间顺序串成多程)----
        ordered: list[str] = []
        for _, v in sorted(legs, key=lambda x: x[0]):
            if v not in ordered:
                ordered.append(v)

        # ---- 装/卸港 ----
        pol = _loc_short(origin) or _loc_text(origin)
        pod_loc = self._arrival_location(containers_raw, dest) or dest
        pod = _loc_short(pod_loc) or _loc_text(pod_loc)

        # ---- 备注 ----
        notes: list[str] = []
        if data.get("is_container_search"):
            notes.append("按箱号查询")
        if containers:
            notes.append(f"{len(containers)} 箱")
            types = sorted({c.type_size for c in containers if c.type_size})
            if types:
                notes.append("箱型 " + "/".join(types))
        if data.get("is_cancelled_shipment"):
            notes.append("该票已取消")
        if data.get("unassigned_containers"):
            notes.append(f"另有 {data['unassigned_containers']} 箱尚未分配到该票")
        if arrived:
            notes.append("已到港")
        elif eta:
            notes.append("在途")
        if arrival_note:
            notes.append(arrival_note)
        if data.get("last_update_time"):
            notes.append(f"官网更新 {_norm_dt(data['last_update_time'])}")
        if not self._service(data):
            notes.append("官网未提供航线服务代码")

        return TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=status,
            message=" · ".join(notes),
            vessel_voyage=" → ".join(ordered),
            service=self._service(data),
            receipt=_loc_text(origin),
            pol=pol,
            pol_code=str(origin.get("location_code") or ""),
            pol_terminal=str(origin.get("terminal") or ""),
            etd=etd,
            pod=pod,
            pod_code=str(dest.get("location_code") or ""),
            pod_terminal=str(dest.get("terminal") or ""),
            eta=eta,
            delivery=_loc_text(dest),
            eta_scheduled=not arrived,
            source_updated_at=_norm_dt(data.get("last_update_time") or ""),
            containers=containers,
            events=events,
        )

    # ---- 到港相关的小工具 ----
    @staticmethod
    def _iter_events(containers_raw: list[dict]):
        for c in containers_raw:
            for loc in c.get("locations") or []:
                for e in loc.get("events") or []:
                    yield loc, e

    def _arrival(self, containers_raw: list[dict], dest: dict) -> tuple[str, bool, str]:
        """返回 (到港时间, 是否已实际到港, 需要写进备注的说明)。

        · 目的地(按 location_code 或城市比对)有到港事件 → 取该事件
          (event_time_type=ACTUAL → 已到港;EXPECTED → 预计到港)
        · 目的地没有到港事件(典型:"送货到门"的票,马士基给的目的地是客户处)→ 取最后一程到港:
            - 它是 EXPECTED → 当作预计到港;
            - 它是 ACTUAL 且其后确实发生了提货/还箱等进口动作 → 已到港;
            - 它是 ACTUAL 但后段毫无动静 → 无法确认是否到的是最终卸货港,
              **宁可不出到港时间**(只提示"当前已到 X"),也不给一个可能错的日期
        """
        dest_code = (dest.get("location_code") or "").strip()
        dest_city = (dest.get("city") or "").strip().upper()

        arrivals: list[dict] = []
        all_events: list[dict] = []
        for loc, e in self._iter_events(containers_raw):
            act = _norm_act(e.get("activity"))
            all_events.append({
                "time": e.get("event_time") or "",
                "act": act,
                "actual": (e.get("event_time_type") or "").upper() == "ACTUAL",
                "city": (loc.get("city") or "").strip().upper(),
                "code": (loc.get("location_code") or "").strip(),
            })
            if act in _ARRIVAL_ACTS:
                arrivals.append(all_events[-1])
        if not arrivals:
            return "", False, ""

        arrivals.sort(key=lambda a: a["time"])
        at_dest = [a for a in arrivals
                   if (dest_code and a["code"] == dest_code) or (dest_city and a["city"] == dest_city)]
        if at_dest:
            a = at_dest[-1]
            return _norm_dt(a["time"]), bool(a["actual"]), ""

        a = arrivals[-1]
        if not a["actual"]:
            return _norm_dt(a["time"]), False, ""
        later_import = any(e["time"] >= a["time"] and e["act"] in _POST_ARRIVAL_ACTS for e in all_events)
        if later_import:
            return _norm_dt(a["time"]), True, ""
        place = a["city"] or a["code"]
        return "", False, f"官网最新只到 {place},最终卸货港到港时间尚未给出"

    def _arrival_location(self, containers_raw: list[dict], dest: dict) -> dict:
        """到港事件所在的地点(用作卸货港展示);找不到则回退到接口给的 destination。"""
        dest_code = (dest.get("location_code") or "").strip()
        dest_city = (dest.get("city") or "").strip().upper()
        best: tuple[str, dict] | None = None
        for loc, e in self._iter_events(containers_raw):
            if _norm_act(e.get("activity")) not in _ARRIVAL_ACTS:
                continue
            t = e.get("event_time") or ""
            if best is None or t >= best[0]:
                best = (t, loc)
        if not best:
            return {}
        loc = best[1]
        code = (loc.get("location_code") or "").strip()
        city = (loc.get("city") or "").strip().upper()
        if (dest_code and code == dest_code) or (dest_city and city == dest_city):
            return loc
        return dest

    @staticmethod
    def _first_departure(containers_raw: list[dict]) -> str:
        """开船时间:装货港的"离港"事件;没有则退化为"装船"时间。"""
        times = []
        loads = []
        for c in containers_raw:
            for loc in c.get("locations") or []:
                for e in loc.get("events") or []:
                    act = _norm_act(e.get("activity"))
                    t = e.get("event_time") or ""
                    if act == "containerdeparture":
                        times.append(t)
                    elif act == "load":
                        loads.append(t)
        src = times or loads
        return _norm_dt(min(src)) if src else ""

    @staticmethod
    def _service(data: dict) -> str:
        """航线服务代码:该接口不提供(与 MSC/ONE/长锦 一样留空)。"""
        return ""
