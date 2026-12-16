"""按提单号/单号前缀自动识别承运人(数据源)并分流查询。

规则集中在 _BL_RULES / _CNTR_RULES,新增船司时在此加一行即可。
识别顺序:提单规则 → 箱号规则 → 未识别。
"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

from .adapters import ADAPTERS, get_adapter
from .adapters.base import query_with_retry
from .cache import RESULT_CACHE
from .models import TrackRecord, TrackStatus

# ---- 规则:正则(编译,^$ 锚定) → 适配器 key / 特殊标记 ----
# DISABLED:识别到但适配器未启用(预留:如将来某些源需企业 Key 而暂不启用)
DISABLED = "!DISABLED"

_BL_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^(?:COSU|COAU)\d{9,12}$"), "cosco"),             # 中远海运 提单(COSU/COAU)
    # 泛亚航运(中远海运集运旗下)签发的 PASU 提单,同样走中远海运适配器(如 PASU0000000001)
    (re.compile(r"^PASU\d{9,12}$"), "cosco"),
    # 地中海航运:提单(MEDU+2 字母+数字,如 MEDUXX000000)与箱号(MEDU+7 位)共用同一查询通道;
    # 177IEPBWS00000 这类订舱号也已实测(数字+字母+数字),查询时自动切换订舱模式。
    (re.compile(r"^MEDU[A-Z0-9]{5,14}$"), "msc"),
    (re.compile(r"^\d{3}[A-Z]{6}\d{5}$"), "msc"),
    (re.compile(r"^OOLU\d{9,12}$"), "oocl"),                      # 东方海外 提单(如 OOLU0000000000)
    # 达飞 CMA CGM:提单(CMDU+…),以及订舱号/客户参考号(实测样例形如 ISB0000000 / GEN0000000)
    (re.compile(r"^CMDU[A-Z0-9]{5,14}$"), "cma_cgm"),
    (re.compile(r"^(?:ISB|GEN)\d{6,9}$"), "cma_cgm"),
    # CNC(达飞集团):CPL + 7 位数字,2026-10 以 CPL0000000/CPL0000001 实测。
    (re.compile(r"^CPL\d{7}$"), "cnc"),
    (re.compile(r"^SNKO\d{12}$"), "sinokor"),                    # 长锦商船 16 位
    # 新海丰 SITC:提单号 SITC/SITG/SITT/SITY 开头(实测 SITT、SITY 两前缀均在 SITC 自家接口查到数据)
    (re.compile(r"^SIT[A-Z][A-Z0-9]{6,16}$"), "sitc"),
    # 兴亚海运:提单号 HASL 开头(前缀资料「兴亚,前缀一般是 HASLNR」;实测 ebiz.heungaline.com 可查)
    (re.compile(r"^HASL[A-Z0-9]{6,16}$"), "heung_a"),
    # 现代商船 HMM:提单号 HDMU 开头(实测 hmm21.com 公开 Track & Trace 可查)
    (re.compile(r"^HDMU[A-Z0-9]{6,16}$"), "hmm"),
    # 海洋网联 ONE:提单号 ONEY 开头(官方要求取末 12 位、去 ONEY 前缀,适配器会自动处理)
    (re.compile(r"^ONEY[A-Z0-9]{6,16}$"), "one"),
    (re.compile(r"^EGLV\d{12}$"), "evergreen"),                   # 长荣 EGLV 提单(16 位)
    # 赫伯罗特提单号(HLCU + 字母…):浏览器桥两步查询(先查箱号,再查该箱的到港信息)
    (re.compile(r"^HLCU[A-Z][A-Z0-9]{4,}$"), "hapag_lloyd"),
    # 阳明海运 Yang Ming —— 官网口径(2026-09 实测官网 Shipment Management 页面提示原文:
    #   `ex. W123456789 (without prefix "YMJA")`;碳排页 B/L 输入框校验正则 /^[A-Za-z]\d{9}$/)。
    # 结论:提单号 = 前缀 YMJA + 单号本体(1 位字母 + 9 位数字),共 14 位,如 YMJAN000000000;
    #       官网也接受**不带前缀的本体**(N000000000),两种写法服务端都能查到同一票(已实测)。
    # 注:旧规则按 "YM + 月名缩写" 猜(如 YMJAN… 里的 JAN 恰好像 1 月),属误读 ——
    #     本体首字母换成别的字母(如 YMJAQ000000000)旧规则会漏识别,故按官网口径改写。
    (re.compile(r"^YMJA[A-Z]\d{9}$"), "yang_ming"),
    # 不带前缀的单号本体(1 位字母 + 9 位数字;官网页面明确要求填这种)
    (re.compile(r"^[A-Z]\d{9}$"), "yang_ming"),
    # 以星航运 ZIM:提单号 = ZIMU + 3 位字母数字 + 7 位数字(共 14 位,如 ZIMUTST0000001)。
    # 依据:官网 zimchina.com 追踪页(XHR/complete-result 返回 referenceType="BL" 的实测形状);
    # 注意 ZIMU 同时也是箱号前缀(箱号 = ZIMU + 7 位数字,靠长度区分,见下方箱主表)。
    (re.compile(r"^ZIMU[A-Z0-9]{3}\d{7}$"), "zim"),
    # 万海航运 WAN HAI:实测提单号 120GA00001 = 3 位数字 + 2 位字母 + 5 位数字(共 11 位)。
    # ⚠️ **未确认**:官网没有公开的编码规则说明,此形状是按唯一真实样例归纳的保守规则;
    #    与其它船司现有规则不冲突(别家都是字母前缀),但若出现误判请手动选择数据源。
    (re.compile(r"^\d{3}[A-Z]{2}\d{5}$"), "wanhai"),
    # 马士基 Maersk:提单号为 **9 位字符**(官网追踪页 FAQ 原文:"The Bill of Lading (BL)
    # number consists of 9 characters.");实测样例 900000003 为 9 位纯数字。
    # 放在最后:其它船司都带字母前缀,不会被这条抢走。
    (re.compile(r"^\d{9}$"), "maersk"),
]

# 箱号:4 位箱主代码前缀 → 承运人
# 注:GESU/TLLU/UACU 等为租箱公司代码(非船司专属),赫伯罗特常用;
#     若该箱并非赫伯罗特承运,官网会返回"无记录",不会串到别家数据。
_CNTR_OWNER: dict[str, str] = {
    "EGLV": "evergreen", "EGSU": "evergreen", "EISU": "evergreen", "EMCU": "evergreen",
    "YMLU": "yang_ming",                   # 阳明自有箱(官网 VGM 页面示例原文 "(e.g.YMLU0000001)")
    "HLCU": "hapag_lloyd", "HLXU": "hapag_lloyd", "HLBU": "hapag_lloyd",
    "GESU": "hapag_lloyd", "TLLU": "hapag_lloyd", "UACU": "hapag_lloyd",
    "CSNU": "cosco", "COSU": "cosco",      # 中远海运自有箱(实测 CSNU0000002 可查)
    "PASU": "cosco",                       # 泛亚航运(PanAsia)箱,同属中远海运集运体系
    "OOLU": "oocl",                        # 东方海外自有箱
    "MEDU": "msc",                         # 地中海航运自有箱
    "MSKU": "maersk", "MRKU": "maersk", "MRSU": "maersk",   # 马士基自有箱
    "ZIMU": "zim",                         # 以星自有箱(实测 ZIMU+7 位数字走同一接口,返回 unitListItem)
}
_CNTR_RE = re.compile(r"^([A-Z]{4})\d{7}$")


def identify(sid: str) -> Optional[str]:
    """返回适配器 key;DISABLED 表示已知但未启用;None 表示无法识别。"""
    s = sid.strip().upper()
    for pat, key in _BL_RULES:
        if pat.match(s):
            return key
    m = _CNTR_RE.match(s)
    if m:
        return _CNTR_OWNER.get(m.group(1))
    return None


def looks_like_id(sid: str) -> bool:
    """是否是本工具认识的「单号 / 箱号」形状。

    与 identify() 共用同一批规则(不会各自漂移),供 UI 判断
    "SNKO-000000000001 这种被分隔符切开的输入该不该拼回去"。
    """
    s = sid.strip().upper()
    if any(pat.match(s) for pat, _ in _BL_RULES):
        return True
    return _CNTR_RE.match(s) is not None


def identify_note(sid: str) -> str:
    """给 UI/提示用的可读说明(用于未识别/禁用单号)。"""
    s = sid.strip().upper()
    key = identify(s)
    if key is None:
        return "无法按前缀识别承运人,请手动选择数据源"
    if key == DISABLED:
        return "识别为赫伯罗特(Hapag-Lloyd),该数据源未启用(需企业 API Key)"
    ad = get_adapter(key)
    return f"识别为 {ad.display_name if ad else key}"


class RouterRunner:
    """多数据源分流执行器:对每个单号识别承运人,用对应适配器查询。"""

    def __init__(self, interval: float = 0.6, retries: int = 3, retry_delay: float = 2.0):
        self.interval = interval
        self.retries = retries
        self.retry_delay = retry_delay
        self._stop = False
        self._last_ts = 0.0

    def request_stop(self) -> None:
        self._stop = True

    def _throttle(self) -> None:
        wait = self.interval - (time.monotonic() - self._last_ts)
        if wait > 0:
            time.sleep(wait)
        self._last_ts = time.monotonic()

    def run(
        self,
        ids: list[str],
        progress: Optional[Callable[[int, int, str], None]] = None,
        on_record: Optional[Callable[[TrackRecord], None]] = None,
        force_refresh: bool = False,
    ) -> list[TrackRecord]:
        """按船司分组并行查询:跨船司并行、同船司串行限速;浏览器桥源走串行车道。

        单站请求频率与串行模式一致(每线程内仍限速+重试),不增加被风控的风险。
        """
        self._stop = False
        results: list[TrackRecord] = []
        total = len(ids)
        lock = threading.Lock()
        done = [0]   # 已完成的票数(进度条用)

        def _emit(rec: TrackRecord, text: str) -> None:
            results.append(rec)
            if on_record:
                on_record(rec)
            with lock:
                done[0] += 1
                i = done[0]
            if progress:
                progress(i, total, text)

        def _err_rec(sid: str, source_key: str, source_name: str, msg: str) -> TrackRecord:
            return TrackRecord(query_id=sid, source_key=source_key, source_name=source_name,
                               status=TrackStatus.ERROR, message=msg)

        # ---- 1. 按前缀识别分组;无法识别的立即出结果 ----
        groups: dict[str, list[str]] = {}
        for sid in ids:
            key = identify(sid)
            if key is None:
                _emit(_err_rec(sid, "", "—", "无法按前缀识别承运人,请手动选择数据源"),
                      f"无法识别 · {sid}")
            elif key == DISABLED:
                _emit(_err_rec(sid, "", "赫伯罗特(未启用)",
                               "识别为赫伯罗特,该源未启用(需企业 API Key)"),
                      f"赫伯罗特未启用 · {sid}")
            elif get_adapter(key) is None:
                _emit(_err_rec(sid, "", "—", f"适配器未注册: {key}"), f"适配器缺失 · {sid}")
            else:
                groups.setdefault(key, []).append(sid)

        # ---- 2. 组内串行查询(每组一个会话、独立限速)----
        def run_group(key: str, sids: list[str]) -> None:
            adapter = get_adapter(key)
            pending: list[str] = []
            for sid in sids:
                cached = None if force_refresh else RESULT_CACHE.get(adapter.key, sid)
                if cached is None:
                    pending.append(sid)
                else:
                    _emit(cached, "本地缓存")
            if not pending or self._stop:
                return
            try:
                session = adapter.create_session()
            except Exception as e:  # noqa: BLE001 - 单家初始化失败不能拖垮整批
                for sid in pending:
                    _emit(_err_rec(sid, adapter.key, adapter.display_name,
                                   f"数据源初始化失败: {e}"),
                          f"初始化失败 · {sid}")
                return
            last_ts = [0.0]

            def throttle() -> None:
                wait = self.interval - (time.monotonic() - last_ts[0])
                if wait > 0:
                    time.sleep(wait)
                last_ts[0] = time.monotonic()

            try:
                for sid in pending:
                    if self._stop:
                        break
                    if progress:
                        with lock:
                            cur = done[0] + 1
                        progress(min(cur, total), total, f"{identify_note(sid)} · {sid}")
                    throttle()
                    rec = query_with_retry(
                        adapter, sid, session, self.retries, self.retry_delay,
                        should_stop=lambda: self._stop,
                    )
                    RESULT_CACHE.put(adapter.key, sid, rec)
                    status = "完成" if rec.status is not TrackStatus.ERROR else f"失败: {rec.message}"
                    _emit(rec, status)
            finally:
                try:
                    session.close()
                except Exception:
                    pass

        # ---- 3. 车道拆分:纯 HTTP 源并行;浏览器桥源共用一个串行车道 ----
        browser_keys = [k for k in groups if getattr(get_adapter(k), "uses_browser", False)]
        http_keys = [k for k in groups if k not in browser_keys]

        with ThreadPoolExecutor(max_workers=5, thread_name_prefix="track") as pool:
            futures = [pool.submit(run_group, k, groups[k]) for k in http_keys]
            if browser_keys:
                def browser_lane() -> None:
                    for k in browser_keys:
                        if self._stop:
                            break
                        run_group(k, groups[k])
                futures.append(pool.submit(browser_lane))
            for f in futures:
                f.result()   # 单票异常已由 query_with_retry 兜底,这里只防意外
        return results
