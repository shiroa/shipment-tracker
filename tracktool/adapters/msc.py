"""地中海航运 MSC 适配器。

接入方式(2026-09 实测):**官网公开 JSON 接口,免登录、免 API Key、无需浏览器**。

站点是 Sitecore + Alpine.js,追踪组件的请求写法直接写在页面/main.js 里:
    data-api-url="/api/feature/tools/TrackingInfo"
    Yr({method:"post", url:apiUrl, data:{trackingNumber, trackingMode},
        headers:{"Content-Type":"application/json"}})

    POST https://www.msc.com/api/feature/tools/TrackingInfo
    body: {"trackingNumber": "<单号>", "trackingMode": "0" | "1"}
        trackingMode = "0" → 箱号 **或** 提单号(官网占位符写着 "Enter a Container/Bill of Lading Number")
        trackingMode = "1" → 订舱号
    返回: {"IsSuccess":bool, "Data":{TrackingType, BillOfLadings[], ...}}
          BillOfLadings[i]: {BillOfLadingNumber, NumberOfContainers, GeneralTrackingInfo, ContainersInfo[], Delivered}
          ContainersInfo[i]: {ContainerNumber, ContainerType, PodEtaDate, LatestMove, Delivered, Events[]}
          Events[i]: {Order, Date, Location, UnLocationCode, Description, Detail[船名,航次],
                      EquipmentHandling{Name:码头}, Vessel{IMO,Flag,...}, IntermediaryPortCalls[]}

实测样例:`MEDUXX000000` → 勒布港(FR) → 上海,中转新加坡,预计到港 2026-09-22。
注意:
· 站点在 Akamai 后面(`AKA_A2`/`ak_bmsc` cookie),但**页面与接口用纯 HTTP 均可访问**;
  仍建议先预热一次追踪页(基类 create_session 已做,能拿到 ASP.NET_SessionId 等会话 cookie)。
· 提单号与箱号共用 trackingMode=0;订舱号用 1。适配器会先按 0 查,若查无且单号是纯数字再自动试 1。
· `Detail` 是 [船名, 航次代码];中转票会有多条,故船名航次按程串成 `A / xxx → B / yyy`。
· MSC 未提供"航线服务代码"字段(GeneralTrackingInfo.Transshipments 通常为空),该列留空。

═══════════════════════════════════════════════════════════════════════════
⚠️ 域名选择(2026-10-06 第二轮实测,**这是 500 的真正根因**)
    用户环境里"浏览器能查、程序 500",对照后发现关键差异是**打哪个域名**:
        · www.msc.com 在**直连(中国 IP 出口)时会 302 跳转**到 www.msccargo.cn ——
          浏览器被带过去,后续 XHR 全打 .cn;而本适配器原来把 POST 固定打在 .com 上。
        · 全矩阵实测(同一单号 MEDUXX000001,同一 payload,只换变量):
              域名              出口     预热   UA        结果
              www.msc.com       direct   否    152       ❌ 连接被重置(10054)
              www.msc.com       direct   是    152       ❌ HTTP 500(官网 server-error 页,57687 B)
              www.msc.com       system   否/是 152       ✅ 200 JSON
              www.msccargo.cn   direct   否/是 152       ✅ 200 JSON
              www.msccargo.cn   system   否/是 152       ✅ 200 JSON
              www.msc.com       direct   否    132       ❌ 403(旧 UA 被拦)
              www.msccargo.cn   direct   否    132       ✅ 200 JSON
          ⇒ **.cn 四组组合全通(连旧 UA 也通),.com 才是脆的那条**
        · cookie 不是关键:.cn 冷请求不带任何 cookie 也 200;
          但"在 .com 预热(被 302 到 .cn)→ 拿 .cn 的会话 → POST .com"这种**跨域错配**会让 .com 更不稳。
    ⇒ 现在:主域名 = **https://www.msccargo.cn**(与浏览器同站、同域预热),备用域名 = www.msc.com
      (海外网络若 .cn 不通,自动退回国际站;可用 TRACKTOOL_MSC_HOST=cn|com 强制主域名)。

⚠️ 代理策略(2026-10-06 第一轮实测)
    同一单号、同一份代码,唯一变量是"走不走本地代理":
        · 系统代理(本机 127.0.0.1:7897)  → HTTP 200 + 正常 JSON
        · 直连(trust_env=False)          → HTTP 500,返回的是**官网自己的错误页**
          (57,687 B 固定不变,`<body class="server-error">`;不是 Akamai 的 Access Denied)
        · 直连重试 3/3 全 500;偶发 ReadTimeout / RemoteDisconnected(curl 直连甚至拿不到响应)
        · 与会话预热无关(预热/不预热都是 500)、与 UA 无关(Chrome125 那次是另一回事:403)
    因此本适配器**自带两级降级**:域名(.cn → .com)与代理策略(system ↔ direct)交叉尝试,
    任何一次成功即在备注里注明用了哪条组合;全部失败才报错。
    (与长荣/马士基相反:那两家是"必须直连",MSC 是"哪条通用哪条",故不能写死 proxy_mode。)
═══════════════════════════════════════════════════════════════════════════
"""
from __future__ import annotations

import os
import re

import requests

from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import (PROXY_DIRECT, PROXY_SYSTEM, AdapterError, BaseAdapter, NotFoundError,
                   ParseError, apply_proxy_mode)

# 主域名 = 中文站(浏览器 msccargo.cn;实测 .cn 在"直连/代理 × 预热/冷启"四种组合下全通);
# 备用域名 = 国际站(海外网络可能只有它能用)。可用环境变量 TRACKTOOL_MSC_HOST=cn|com 强制主域名。
_HOST_CN = "https://www.msccargo.cn"
_HOST_COM = "https://www.msc.com"
_HOST_LABEL = {_HOST_CN: "msccargo.cn", _HOST_COM: "msc.com"}
_API_PATH = "/api/feature/tools/TrackingInfo"
_PAGE_PATH = "/zh/track-a-shipment"
_MODE_ID = "0"          # 箱号 / 提单号
_MODE_BOOKING = "1"     # 订舱号

# ⚠️ Akamai 按 **UA 版本**拦人(实测单变量对照,其余完全相同):
#      Chrome/125 UA → 预热页与接口双双 403
#      Chrome/152 UA → 200(IsSuccess=True)
#   故不能沿用基类里较旧的 UA;若哪天开始 403,把下面这行换成当时最新的稳定版即可。
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36")
_UA_FALLBACKS = (
    _UA,
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36 Edg/152.0.0.0"),
)

_SEP_RE = re.compile(r"[\s\-_.]")
_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?$")

# 官网事件描述 → 中文(子串匹配,容忍用词变体)
_LABEL_MAP = {
    "empty to shipper": "提空箱",
    "empty pickup": "提空箱",
    "export received at cy": "重箱进场",
    "gate in": "重箱进场",
    "export loaded on vessel": "装船",
    "loaded on vessel": "装船",
    "full transshipment discharged": "中转卸船",
    "full transshipment loaded": "中转装船",
    "transshipment discharged": "中转卸船",
    "transshipment loaded": "中转装船",
    "actual time of arrival": "到港",
    "estimated time of arrival": "预计到港",
    "actual time of departure": "开船",
    "estimated time of departure": "预计开船",
    "vessel departure": "开船",
    "import discharged": "卸船",
    "full import discharged": "卸船",
    "empty returned": "还空箱",
    "empty return": "还空箱",
    "delivered": "已交付",
}
# 判断"已到港"用的关键词(实际到港/已交付/已卸船)
_ARRIVED_KEYS = ("actual time of arrival", "full import discharged", "import discharged",
                 "empty returned", "empty return", "delivered")


def _norm_dt(raw: str) -> str:
    """MSC 用 DD/MM/YYYY[ HH:MM] → 统一成 YYYY-MM-DD[ HH:MM]。"""
    m = _DATE_RE.match((raw or "").strip())
    if not m:
        return (raw or "").strip()
    d, mo, y, hh, mi = m.groups()
    out = f"{y}-{int(mo):02d}-{int(d):02d}"
    if hh:
        out += f" {int(hh):02d}:{mi}"
    return out


def _label_cn(desc: str) -> str:
    low = (desc or "").strip().lower()
    for key, cn in _LABEL_MAP.items():
        if key in low:
            return cn
    return (desc or "").strip() or "事件"


class WafBlocked(AdapterError):
    """被官网边缘风控拦截(Akamai),换 UA 或稍后重试才可能恢复。"""

    retryable = False


class ServerError(AdapterError):
    """官网 5xx。

    实测与"走不走本地代理"强相关:直连时 MSC 接口回 500(官网 server-error 页),
    换另一种出口(或反之)常常立刻恢复 —— 故交给上层的"出口降级"处理,而不是直接失败。
    """


class RouteError(AdapterError):
    """网络层失败(超时 / 连接被对端断开)—— 换一条出口往往能好。"""


class MscAdapter(BaseAdapter):
    key = "msc"
    display_name = "地中海航运 MSC"
    id_label = "提单号 / 箱号 / 订舱号"
    home_url = _HOST_CN + _PAGE_PATH          # 与浏览器一致(msc.com 会 302 到中文站)
    warmup_url = home_url                     # 预热一次以建立会话 cookie(注意:必须与 POST 同域)
    help_text = (
        "直接粘贴地中海航运(MSC)的**提单号**(如 MEDUXX000000)、**箱号**或**订舱号**,\n"
        "无需登录、无需 API Key。提单号与箱号走同一通道,订舱号会自动识别。"
    )
    example_id = "MEDUXX000000"
    id_pattern_hint = r"^MEDU[A-Z0-9]{5,14}$"
    request_timeout = 45.0

    def __init__(self) -> None:
        self._ua_index = 0

    # ---------------------------------------------------------------- 输入
    def normalize_input(self, raw: str) -> str:
        """清掉空格/连字符等分隔符(用户常粘成 "MEDU XX000000")。"""
        return _SEP_RE.sub("", (raw or "").strip()).upper()

    # ---------------------------------------------------------------- 会话
    def create_session(self) -> requests.Session:
        """自定义会话:基类的 UA 太旧会被 Akamai 403,这里改用新版 Chrome UA 并预热一次页面。"""
        return self._session_with_mode(self.effective_proxy_mode(), self._hosts()[0])

    def _session_with_mode(self, mode: str, host: str) -> requests.Session:
        """按**指定**代理策略 + **指定**域名建会话(绕过环境变量,供降级重试用)。

        ⚠️ 预热必须与 POST **同域**:实测在 .com 预热会被 302 到 .cn,拿到的会话属于 .cn,
           再 POST .com 就成了跨域错配,是 500 的诱因之一。
        """
        s = requests.Session()
        apply_proxy_mode(s, mode)
        s.headers.update(self._base_headers(_UA_FALLBACKS[self._ua_index]))
        try:                           # 预热以建立会话 cookie;失败不致命
            s.get(host + _PAGE_PATH, timeout=self.request_timeout)
        except requests.RequestException:
            pass
        return s

    def _proxy_modes(self) -> list[str]:
        """[主策略, 备用策略] —— 主策略来自环境/默认,备用是另一种出口。"""
        first = self.effective_proxy_mode()
        return [first, PROXY_DIRECT if first == PROXY_SYSTEM else PROXY_SYSTEM]

    def _hosts(self) -> list[str]:
        """[主域名, 备用域名]。默认中文站优先;TRACKTOOL_MSC_HOST=com 可强制国际站优先。"""
        forced = (os.environ.get("TRACKTOOL_MSC_HOST") or "").strip().lower()
        if forced in ("com", "msc.com", "global"):
            return [_HOST_COM, _HOST_CN]
        return [_HOST_CN, _HOST_COM]

    def _attempt_plan(self) -> list[tuple[str, str]]:
        """尝试顺序:主域名(主出口 → 备出口)→ 备域名(主出口 → 备出口)。

        第一个组合就是"默认组合":默认环境下一次即中,不会有多余请求。
        """
        modes = self._proxy_modes()
        return [(host, mode) for host in self._hosts() for mode in modes]

    @staticmethod
    def _mode_label(mode: str) -> str:
        return "直连" if mode == PROXY_DIRECT else "系统代理"

    @staticmethod
    def _combo_label(host: str, mode: str) -> str:
        return f"{_HOST_LABEL.get(host, host)}/{MscAdapter._mode_label(mode)}"

    @staticmethod
    def _base_headers(ua: str) -> dict:
        return {
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }

    # ---------------------------------------------------------------- 请求
    @staticmethod
    def _headers(host: str) -> dict:
        return {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Origin": host,
            "Referer": host + _PAGE_PATH,
            "X-Requested-With": "XMLHttpRequest",
        }

    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not sid:
            raise AdapterError("单号为空")

        # 两级降级:① 域名(.cn ↔ .com,针对 5xx/网络失败)② 出口(直连 ↔ 系统代理)③ UA 轮换(针对 403)
        # 实测:.cn(浏览器同站)四种组合全通;.com 在直连时会回 500/连接重置 —— 所以主域名用 .cn,
        # 万一 .cn 在某些网络(如海外)不通,再自动退回 .com;每条组合上遇到 403 才轮换 UA。
        plan = self._attempt_plan()
        primary = plan[0]
        last_err: Exception | None = None
        for host, mode in plan:
            sess = session if (host, mode) == primary else self._session_with_mode(mode, host)
            for _ in range(len(_UA_FALLBACKS)):
                try:
                    payload = self._post(sess, host, sid, _MODE_ID)
                    if self._is_not_found(payload):
                        # mode 0 查不到就再试订舱号。订舱号不一定是纯数字:
                        # 2026-10 实测 177IEPBWS00000 只有 mode=1 才能命中。
                        payload = self._post(sess, host, sid, _MODE_BOOKING)
                    rec = self._parse(payload, sid)
                    if (host, mode) != primary:      # 非默认组合才成功 → 在备注里说明,便于排查网络问题
                        note = (f"首次走{self._combo_label(*primary)}失败,"
                                f"已改用{self._combo_label(host, mode)}重试成功")
                        rec.message = f"{rec.message} · {note}" if rec.message else note
                    if host != primary[0]:           # 用的是备用域名 → 记下实际核查地址
                        rec.detail_url = host + _PAGE_PATH
                    return rec
                except WafBlocked as e:                  # 403:同一组合换 UA 再试
                    last_err = e
                    self._ua_index = (self._ua_index + 1) % len(_UA_FALLBACKS)
                    sess.headers.update(self._base_headers(_UA_FALLBACKS[self._ua_index]))
                except (ServerError, RouteError) as e:    # 5xx / 网络失败:换下一个组合
                    last_err = e
                    break
        if isinstance(last_err, WafBlocked):
            raise WafBlocked(
                f"{last_err}(已尝试 {len(_UA_FALLBACKS)} 个 UA × {len(plan)} 条域名/出口组合,请稍后重试)")
        tried = "、".join(self._combo_label(h, m) for h, m in plan)
        raise AdapterError(f"MSC 查询失败(已尝试 {tried}):{last_err}")

    def _post(self, session: requests.Session, host: str, sid: str, mode: str) -> dict:
        try:
            resp = session.post(host + _API_PATH,
                                json={"trackingNumber": sid, "trackingMode": mode},
                                headers=self._headers(host), timeout=self.request_timeout)
        except requests.RequestException as e:
            # 网络层失败(超时/连接被断):实测直连打 .com 时常见,换域名/出口通常就好
            raise RouteError(f"请求 MSC 接口失败({_HOST_LABEL.get(host, host)}): {e}") from e
        if resp.status_code == 403:
            raise WafBlocked("被 MSC 官网边缘风控拦截(HTTP 403,通常是 UA 版本过旧)")
        if resp.status_code >= 500:
            raise ServerError(
                f"{_HOST_LABEL.get(host, host)} 接口返回 HTTP {resp.status_code}"
                f"({'官网错误页 server-error' if 'server-error' in resp.text[:4000] else resp.headers.get('content-type', '?')})")
        if resp.status_code != 200:
            raise AdapterError(f"MSC 接口返回 HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as e:
            raise ParseError("MSC 接口未返回 JSON(站点可能改版)") from e
        if not isinstance(data, dict):
            raise ParseError("MSC 响应结构异常")
        return data

    @staticmethod
    def _is_not_found(payload: dict) -> bool:
        if payload.get("IsSuccess"):
            return False
        msg = payload.get("Data")
        return isinstance(msg, str) and any(k in msg for k in ("未找到", "not found", "No result"))

    # ---------------------------------------------------------------- 解析
    def _parse(self, payload: dict, sid: str) -> TrackRecord:
        if not payload.get("IsSuccess"):
            msg = payload.get("Data")
            raise NotFoundError(str(msg) if msg else f"官网无此单号记录: {sid}")

        data = payload.get("Data") or {}
        bills = [b for b in (data.get("BillOfLadings") or []) if isinstance(b, dict)]
        if not bills:
            raise NotFoundError(f"官网无此单号记录: {sid}")

        first = bills[0]
        # 多提单(按箱号查可能命中多票):主字段取第一票,箱与事件合并
        gi = first.get("GeneralTrackingInfo") or {}
        containers: list[ContainerInfo] = []
        events: list[TrackEvent] = []
        vessels: list[str] = []
        arrived = False
        eta = ""
        latest_move = ""
        for bill in bills:
            info = bill.get("GeneralTrackingInfo") or {}
            if not eta:
                eta = _norm_dt(str(info.get("FinalPodEtaDate") or ""))
            for c in (bill.get("ContainersInfo") or []):
                if not isinstance(c, dict):
                    continue
                cnum = str(c.get("ContainerNumber") or "").strip()
                if cnum:
                    bits = []
                    if c.get("LatestMove"):
                        bits.append(f"状态 {c['LatestMove']}")
                    if c.get("PodEtaDate"):
                        bits.append(f"卸港时间 {_norm_dt(str(c['PodEtaDate']))}")
                    if c.get("Delivered"):
                        bits.append("已交付")
                    containers.append(ContainerInfo(
                        number=cnum, type_size=str(c.get("ContainerType") or "").strip(),
                        qty=1, note=" · ".join(bits),
                    ))
                if not latest_move:
                    latest_move = str(c.get("LatestMove") or "").strip()
                if c.get("Delivered"):
                    arrived = True
                for ev in self._events_of(c):
                    events.append(ev)
                for ev in self._intermediary_events(c):
                    events.append(ev)
                for vv in self._vessels_of(c):
                    if vv.split(" / ")[0] not in [x.split(" / ")[0] for x in vessels]:
                        vessels.append(vv)
                    else:                      # 同一船出现更晚的航次代码 → 以最新为准
                        vessels = [vv if x.split(" / ")[0] == vv.split(" / ")[0] else x
                                   for x in vessels]

        for e in events:
            if "到港" in e.label and "预计" not in e.label:
                arrived = True
            if not eta and e.label == "预计到港":
                eta = e.datetime
        events.sort(key=lambda e: e.datetime or "9999")

        status = (TrackStatus.OK_ARRIVED if arrived else
                  TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)

        notes = []
        if len(bills) > 1:
            notes.append(f"命中 {len(bills)} 个提单")
        if data.get("TrackingType"):
            notes.append(str(data["TrackingType"]))
        if first.get("NumberOfContainers"):
            notes.append(f"{first['NumberOfContainers']} 箱")
        if latest_move:
            notes.append(f"当前箱位 {latest_move}")
        notes.append("已交付" if arrived else "在途")

        return TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=status,
            message=" · ".join(notes),
            vessel_voyage=" → ".join(vessels),
            service="",                     # MSC 未提供航线服务代码
            receipt=str(gi.get("ShippedFrom") or "").strip(),
            pol=str(gi.get("PortOfLoad") or gi.get("ShippedFrom") or "").strip(),
            etd=self._etd_of(events),
            pod=str(gi.get("PortOfDischarge") or gi.get("ShippedTo") or "").strip(),
            eta=eta,
            delivery=str(gi.get("ShippedTo") or "").strip(),
            eta_scheduled=not arrived,
            source_updated_at=_norm_dt(str(data.get("CurrentDate") or "")),
            containers=containers,
            events=events,
        )

    # ---- 事件 ----
    @staticmethod
    def _events_of(container: dict) -> list[TrackEvent]:
        out = []
        for ev in (container.get("Events") or []):
            if not isinstance(ev, dict):
                continue
            detail = [str(x) for x in (ev.get("Detail") or []) if x]
            terminal = str((ev.get("EquipmentHandling") or {}).get("Name") or "").strip()
            loc = str(ev.get("Location") or "").strip()
            if terminal and terminal.upper() not in loc.upper():
                loc = f"{loc} / {terminal}" if loc else terminal
            out.append(TrackEvent(
                label=_label_cn(str(ev.get("Description") or "")),
                reference=" / ".join(detail[:2]),
                location=loc,
                datetime=_norm_dt(str(ev.get("Date") or "")),
                raw_label=str(ev.get("Description") or ""),
            ))
        return out

    @staticmethod
    def _intermediary_events(container: dict) -> list[TrackEvent]:
        """途经港靠泊(IntermediaryPortCalls)—— 中转航线上很有用。"""
        out = []
        for ev in (container.get("Events") or []):
            if not isinstance(ev, dict):
                continue
            for call in (ev.get("IntermediaryPortCalls") or []):
                if not isinstance(call, dict):
                    continue
                name = str(call.get("LocationName") or "").strip()
                country = str(call.get("Country") or "").strip()
                where = f"{name}, {country}" if country else name
                if call.get("Eta"):
                    out.append(TrackEvent(label="途经港·预计到港", reference="", location=where,
                                          datetime=_norm_dt(str(call["Eta"])),
                                          raw_label="IntermediaryPortCall ETA"))
                if call.get("Etd"):
                    out.append(TrackEvent(label="途经港·预计离港", reference="", location=where,
                                          datetime=_norm_dt(str(call["Etd"])),
                                          raw_label="IntermediaryPortCall ETD"))
        return out

    @staticmethod
    def _vessels_of(container: dict) -> list[str]:
        """从 "Detail=[船名, 航次]" 提取船名航次链。

        同一船可能出现在多个事件上且航次代码不同(实测 MSC SONIA 在中转装船段是
        QX630E、到港段是 QB636W —— MSC 的 SVVD 随航段服务变化),故**同一船名取最后一次**,
        这样主表展示的正是"将要到港的那一程"。
        """
        order: list[str] = []
        latest: dict[str, str] = {}
        for ev in sorted(container.get("Events") or [], key=lambda x: x.get("Order") or 0):
            if not isinstance(ev, dict):
                continue
            detail = [str(x) for x in (ev.get("Detail") or []) if x]
            if len(detail) >= 2 and re.match(r"^[A-Z]{2}\d{3}[A-Z]$", detail[1] or ""):
                name = detail[0]
                if name not in latest:
                    order.append(name)
                latest[name] = f"{name} / {detail[1]}"
        return [latest[n] for n in order]

    @staticmethod
    def _etd_of(events: list[TrackEvent]) -> str:
        """开船时间:优先真实离港事件,退化到最早的装船事件(官网未给"离港"时)。"""
        for label in ("开船", "预计开船"):
            for e in events:
                if e.label == label:
                    return e.datetime
        for e in events:
            if e.label == "装船":
                return e.datetime
        return ""
