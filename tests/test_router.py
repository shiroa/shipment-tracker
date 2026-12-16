"""自动识别路由测试:混合多家船司单号 + 未知/禁用前缀。

用法: .venv\\Scripts\\python tests/test_router.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tracktool.models import TrackStatus
from tracktool.router import RouterRunner, identify, identify_note

IDS = [
    "SNKO000000000001",      # 长锦商船
    "YMJAN000000000",        # 阳明海运
    "EGLV000000000000",      # 长荣海运(已改直连,不再受本机代理影响)
    "ZIMUTST0000001",        # 以星航运(纯 HTTP 接口)
    "900000003",             # 马士基(9 位数字提单号,浏览器桥)
    "HLCUTST260000003",      # 赫伯罗特提单号(匿名不可查,应给出改用箱号的提示)
    "GESU0000001",           # 赫伯罗特箱号(匿名可查,浏览器桥)
    "120GA00001",           # 万海 WAN HAI 提单号(浏览器桥 / Incapsula)
    "ABCDE123456789",        # 无法识别
]


def test_identify() -> None:
    """纯离线:把 router.py 的规则表逐条钉住(每家电表一行代表案例)。

    规则详情与出处见 `提单号匹配规则.md`;这里只做回归,不联网。
    """
    print("== 前缀识别(离线,不联网)==")
    expected = {
        "COSU0000000001": "cosco",        # 中远海运
        "COAU0000000001": "cosco",        # 中远海运(COAU 号段)
        "PASU0000000001": "cosco",        # 泛亚航运(走中远适配器)
        "MEDUXX000000": "msc",            # 地中海航运
        "177IEPBWS00000": "msc",          # 地中海航运订舱号(2026-10 实测)
        "CMDU0000001": "cma_cgm",         # 达飞(CMDU…)
        "CPL0000000": "cnc",              # CNC 订舱号(达飞集团查询链路)
        "ISB0000000": "cma_cgm",          # 达飞(参考号形态)
        "SNKO000000000001": "sinokor",    # 长锦商船
        "SITTKSH0000000": "sitc",         # 新海丰 SITC
        "HASLK00000000000": "heung_a",    # 兴亚海运
        "HDMUTEST00000003": "hmm",        # 现代商船
        "ONEYRICGS0000000": "one",        # 海洋网联 ONE
        "EGLV000000000000": "evergreen",  # 长荣海运
        "YMJAN000000000": "yang_ming",    # 阳明(带 YMJA 前缀)
        "N000000000": "yang_ming",        # 阳明(官网口径:不带前缀的本体)
        "ZIMUTST0000001": "zim",          # 以星 ZIM 提单号(ZIMU+3 位+7 位数字)
        "ZIMU0000002": "zim",             # 以星自有箱号(ZIMU+7 位数字)
        "120GA00001": "wanhai",          # 万海 WAN HAI 提单号(3 数字+2 字母+5 数字,规则未确认)
        "120GA0960": None,               # 万海形态但位数不对(10 位)→ 不识别
        "TCLU0000001": None,              # 租箱公司代码:不识别(需手动选源)
        "900000003": "maersk",            # 马士基(9 位纯数字)
        "HLCUTST260000003": "hapag_lloyd",   # 赫伯罗特提单号
        "GESU0000001": "hapag_lloyd",        # 赫伯罗特箱号(租箱公司代码)
        "MSKU0000002": "maersk",             # 马士基自有箱
        "YMLU0000001": "yang_ming",          # 阳明自有箱
        "CSNU0000002": "cosco",              # 中远自有箱
        "ABCDE123456789": None,              # 无法识别
        "12345678": None,                    # 8 位数字:无规则命中
        "9000000030": None,                  # 10 位纯数字:无规则命中
    }
    for sid, want in expected.items():
        got = identify(sid)
        print(f"  {sid:22s} -> {got}   ({identify_note(sid)})")
        assert got == want, f"{sid}: expect {want}, got {got}"
    print("PASS: 前缀识别规则全部正确")


def main() -> int:
    test_identify()

    print("\n== 分流批量查询(含浏览器桥,首次会启动 Chrome,请稍候)==")
    runner = RouterRunner(interval=0.5, retries=2)
    recs = runner.run(IDS)
    by_id = {r.query_id: r for r in recs}

    # 先打印实际结果(便于定位失败原因),再逐条断言
    for sid in IDS:
        r = by_id[sid]
        print(f"  {sid:22s} [{r.source_name}] {r.status.value} | ETA {r.eta} | {r.message[:44]}")

    problems = []
    for sid, want in (("SNKO000000000001", "长锦商船 Sinokor e-Service"),
                      ("YMJAN000000000", "阳明海运 Yang Ming"),
                      ("EGLV000000000000", "长荣海运 Evergreen(ShipmentLink)"),
                      ("ZIMUTST0000001", "以星航运 ZIM"),
                      ("900000003", "马士基 Maersk"),
                      ("120GA00001", "万海航运 WAN HAI")):
        if want not in by_id[sid].source_name:
            problems.append(f"{sid} 源不符: {by_id[sid].source_name}")
    # 注:船期数据会随时间变化(在途→已到港),故不断言具体状态,只断言"取到了船期信息"
    for sid in ("SNKO000000000001", "EGLV000000000000", "ZIMUTST0000001", "900000003",
                "120GA00001"):
        r = by_id[sid]
        assert r.status in (TrackStatus.OK_SCHEDULED, TrackStatus.OK_ARRIVED), \
            f"{sid} 应有到港/预计到港结论,实际 {r.status.value} / {r.message[:70]}"
    assert by_id["YMJAN000000000"].status == TrackStatus.OK_ARRIVED, \
        f"阳明: {by_id['YMJAN000000000'].status.value} / {by_id['YMJAN000000000'].message[:80]}"
    assert by_id["YMJAN000000000"].eta, "阳明应有到港时间"
    # 马士基:9 位数字提单号自动识别 → 浏览器桥页内取数
    mk = by_id["900000003"]
    assert mk.eta, "马士基应有到港时间"
    assert any(c.number for c in mk.containers), "马士基未解析出箱号"
    assert "浏览器桥" in mk.source_name, mk.source_name
    # 提单号 → 浏览器桥两步查询(先取箱号,再取该箱到港信息)
    # 提单号 → 浏览器桥两步查询(先取箱号,再取该箱到港信息)
    hlbl = by_id["HLCUTST260000003"]
    # 注:老提单会从官网公开页下线(实测 2026-10 该票已查不到箱号),故允许「未查到该单」;
    #     真正验证赫伯罗特解析的是下面的**箱号**查询(匿名可查)。
    assert hlbl.status in (TrackStatus.OK_SCHEDULED, TrackStatus.OK_ARRIVED,
                           TrackStatus.NO_ARRIVAL, TrackStatus.NOT_FOUND),         f"HL 提单号查询失败: {hlbl.status.value} / {hlbl.message[:90]}"
    if hlbl.status != TrackStatus.NOT_FOUND:
        assert hlbl.containers, f"HL 提单号未解析出箱号: {[c.number for c in hlbl.containers]}"
        # 注:该箱已进终态(空箱已还),官网会撤下到港明细(陷阱 #15),故"有到港时间"或"运输已完成"都算过
        assert hlbl.eta or "运输已完成" in hlbl.message, f"HL 提单号应取到到港结论: {hlbl.message[:90]}"
    else:
        print(f"   ~ HL 提单号已下线(正常): {hlbl.message[:64]}")

    hl = by_id["GESU0000001"]
    # 注:状态是活数据 —— 官网会从「到港(预计)」变成「Vessel arrived | ACT」,进终态后连到港行都会消失,
    #     故只断言"取到了到港结论"(实际到港/预计到港/运输已完成),不写死具体状态。
    assert hl.status in (TrackStatus.OK_SCHEDULED, TrackStatus.OK_ARRIVED, TrackStatus.NO_ARRIVAL), \
        f"HL 箱号查询失败: {hl.status.value} {hl.message[:80]}"
    assert hl.eta or "运输已完成" in hl.message, f"HL 应给出到港结论: {hl.message[:80]}"
    # 注:该票会被船司改配/换船(实测 2026-10 已从 ROTTERDAM EXPRESS 换成 MAERSK CAMBRIDGE 642W),
    #     故只断言"取到了船名航次",不写死船名。
    assert hl.vessel_voyage and re.search(r"[A-Z]{4,}", hl.vessel_voyage), f"HL 应取到船名航次: {hl.vessel_voyage!r}"
    assert by_id["ABCDE123456789"].status == TrackStatus.ERROR and "无法" in by_id["ABCDE123456789"].message, \
        "未知前缀应给出无法识别提示"
    assert not problems, "; ".join(problems)
    print("\nALL ROUTER TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
