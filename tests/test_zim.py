"""以星航运 ZIM 适配器测试。

离线部分用 tests/fixtures/zim/ 里从官网接口抓回来的**真实响应**驱动解析器;
在线部分走完整链路(纯 HTTP,不需要浏览器)。

用法:
  .venv\\Scripts\\python tests/test_zim.py            # 离线解析 + 在线实查
  .venv\\Scripts\\python tests/test_zim.py --offline  # 只跑离线
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:                                        # noqa: BLE001
    pass

from tracktool.adapters import QueryRunner, get_adapter   # noqa: E402
from tracktool.adapters.zim import ZimAdapter             # noqa: E402
from tracktool.models import TrackStatus                  # noqa: E402
from tracktool.router import identify                     # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "zim"
BL = "ZIMUTST0000001"          # 用户提供的实测提单号
CNTR = "TCLU0000001"           # 该票下的箱号(租箱公司代码,路由不识别,需手动选源)


def _load(name: str) -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _parse(name: str, sid: str):
    """直接喂真实响应给解析逻辑(绕过 HTTP,便于离线回归)。"""
    ad = ZimAdapter()
    data = _load(name)
    consg = data.get("consgListItem") or []
    unit = data.get("unitListItem") or []
    if consg:
        return ad._parse(sid, consg[0], consg[0].get("consDetails") or {}, False)
    return ad._parse(sid, unit[0], unit[0], True)


def test_router() -> None:
    cases = {
        BL: "zim",                     # 提单号:ZIMU + 3 位 + 7 位数字
        "ZIMU0000002": "zim",          # ZIM 自有箱号(ZIMU + 7 位数字)
        "ZIMUXXX0000000": "zim",       # 形状合规但不存在的提单号(仍归 ZIM,由官网判"查无")
        "TCLU0000001": None,           # 租箱公司代码:不识别(与马士基 DRYU 同款取舍)
        "900000003": "maersk",         # 既有规则不受影响
        "YMJAN000000000": "yang_ming",
    }
    for sid, want in cases.items():
        got = identify(sid)
        assert got == want, f"{sid}: 识别为 {got},期望 {want}"
    print("PASS 路由识别:ZIMU 提单/自有箱 → zim;租箱不识别;既有规则未受影响")


def test_normalize() -> None:
    a = ZimAdapter()
    assert a.normalize_input(" zimutst-0000001 ") == BL, a.normalize_input(" zimutst-0000001 ")
    assert a.detail_url(BL).endswith("?consnumber=" + BL)
    print("PASS 输入清洗与核查链接(官网深链 ?consnumber=)")


def test_bl_parse() -> None:
    r = _parse("bl_ZIMUTST0000001.json", BL)
    assert r.status == TrackStatus.OK_SCHEDULED, r.status
    assert r.pol.startswith("SAVANNAH (GA)"), r.pol
    assert r.pod.startswith("SHANGHAI (SH)"), r.pod
    assert r.vessel_voyage == "ZIM OPAL / 11W", r.vessel_voyage
    assert r.service == "SAVSNH2", r.service          # ZIM 航线代码(多数船司没有这一列)
    assert r.etd == "2026-08-14 05:00", r.etd
    assert r.eta == "2026-09-13 21:30", r.eta         # = 页面上的 Current ETA 13-Sep
    assert r.eta_scheduled is True
    assert len(r.legs) == 1
    assert r.legs[0].origin_code == "USSAV"
    assert r.legs[0].destination_code == "CNSNH"
    assert r.pol_code == "USSAV" and r.pod_code == "CNSNH"
    assert r.pol_terminal and r.pod_terminal
    assert "延误" in r.message and "2026-09-09 12:00" in r.message, r.message
    assert [c.number for c in r.containers] == ["TCLU0000001"], r.containers
    labels = [e.label for e in r.events]
    for want in ("提空箱(空箱出场)", "出口重箱进场", "装船"):
        assert want in labels, f"事件缺少 {want}:{labels}"
    print(f"PASS 提单解析:{r.pol} → {r.pod} | {r.vessel_voyage} | ETA {r.eta} | {r.message}")


def test_container_parse() -> None:
    r = _parse("cntr_TCLU0000001.json", CNTR)
    assert r.status == TrackStatus.OK_SCHEDULED, r.status
    assert r.eta == "2026-09-13 21:30", r.eta
    assert r.vessel_voyage == "ZIM OPAL / 11W", r.vessel_voyage
    assert [c.number for c in r.containers] == [CNTR], r.containers
    assert "按箱号查询" in r.message, r.message
    assert len(r.events) >= 4, r.events
    print(f"PASS 箱号解析:{CNTR} | {r.pol} → {r.pod} | ETA {r.eta}")


def test_not_found_shapes() -> None:
    """两种"查无"的真实返回形状:提单 ER / 箱号 No cycle data found。"""
    from tracktool.adapters.base import NotFoundError
    ad = ZimAdapter()
    d1 = _load("notfound_bl_ZIMUXXX0000000.json")
    item = (d1.get("consgListItem") or [{}])[0]
    assert item.get("referenceType") == "ER" and not item.get("consDetails"), item
    d2 = _load("notfound_cntr_ZIMU0000001.json")
    cycle = ((d2.get("unitListItem") or [{}])[0].get("cycleStatusDesc") or "")
    assert "no cycle data found" in cycle.lower(), cycle
    print("PASS 查无此单的两种真实形状已固化(fixtures)")


def main() -> int:
    test_router()
    test_normalize()
    test_bl_parse()
    test_container_parse()
    test_not_found_shapes()
    if "--offline" not in sys.argv:
        ad = get_adapter("zim")
        runner = QueryRunner(ad, interval=0.6, retries=2)
        print("\n== 在线实查(纯 HTTP,无需浏览器)==")
        recs = runner.run([BL, CNTR, "ZIMU0000001"],
                          progress=lambda i, n, t: print(f"  [{i}/{n}] {t}", flush=True))
        by_id = {r.query_id: r for r in recs}
        for r in recs:
            print(f"  {r.query_id:18s} [{r.status.value}] {r.pol[:26]} → {r.pod[:26]} | ETA {r.eta} "
                  f"| {r.vessel_voyage} | {len(r.containers)} 箱")
        good = by_id[BL]
        assert good.status in (TrackStatus.OK_ARRIVED, TrackStatus.OK_SCHEDULED), \
            f"{BL} 未取到船期: {good.status.value} / {good.message}"
        assert good.eta, "应有到港时间"
        assert any(c.number == CNTR for c in good.containers), [c.number for c in good.containers]
        assert by_id[CNTR].status in (TrackStatus.OK_ARRIVED, TrackStatus.OK_SCHEDULED), \
            f"箱号查询失败: {by_id[CNTR].message[:80]}"
        assert by_id["ZIMU0000001"].status == TrackStatus.NOT_FOUND, by_id["ZIMU0000001"].status
        print("PASS 在线:提单号 / 箱号 / 不存在的箱号 行为均正确")
    print("\nALL ZIM TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
