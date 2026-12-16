"""马士基适配器测试。

离线部分直接用 `tests/fixtures/maersk/` 里从官网抓回来的**真实响应**驱动解析器,
不联网、不用浏览器,可随时回归;
在线部分(可选 `--live`)走完整链路:浏览器桥 + 页内 fetch + 自动识别路由。

用法:
  .venv\\Scripts\\python tests/test_maersk.py            # 离线解析测试(fixtures)
  .venv\\Scripts\\python tests/test_maersk.py --live      # 追加在线端到端测试(会开 Chrome 窗口)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from tracktool.adapters.maersk import MaerskAdapter          # noqa: E402
from tracktool.models import TrackStatus                     # noqa: E402
from tracktool.router import identify                        # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "maersk"


def _parse(name: str):
    data = json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))
    return MaerskAdapter()._parse(data, name)


def test_router() -> None:
    cases = {
        "900000003": "maersk",        # 提单号:9 位数字
        "900000002": "maersk",
        "MSKU0000002": "maersk",      # 马士基自有箱号
        "27134469": None,             # 8 位,不识别
        "9000000030": None,           # 10 位,不识别
        "SNKO000000000001": "sinokor",
        "COSU0000000001": "cosco",
    }
    for sid, want in cases.items():
        got = identify(sid)
        assert got == want, f"{sid}: 识别为 {got},期望 {want}"
    print("PASS 前缀识别:9 位数字 → 马士基;既有规则未受影响")


def test_bl_900000003() -> None:
    r = _parse("900000003")
    assert r.status == TrackStatus.OK_ARRIVED, r.status
    assert r.pol == "ANTWERP(BE)", r.pol
    assert r.pod == "YANTIAN(CN)", r.pod
    assert r.etd == "2026-06-14 12:32", r.etd
    assert r.eta == "2026-08-14 08:16", r.eta
    assert r.eta_scheduled is False
    assert r.receipt and r.delivery
    assert r.pol_code and r.pod_code
    assert r.pol_terminal and r.pod_terminal
    assert r.source_updated_at
    assert "MANILA EXPRESS / 623E" in r.vessel_voyage, r.vessel_voyage
    assert len(r.containers) == 5, [c.number for c in r.containers]
    assert r.containers[0].number == "DRYU0000001"
    assert r.containers[0].type_size == "40DRY"
    labels = [e.label for e in r.events]
    for want in ("重箱进场", "装船", "开船(离港)", "到港", "卸船", "提重箱出场", "还空箱"):
        assert want in labels, f"事件缺少 {want}:{labels}"
    # 多箱票的去重口径:
    #   · 船舶级里程碑(开船/到港)5 箱时间完全相同 → 只留 1 条
    #   · 箱级动作(进场/装船/卸船/出场/还箱)各箱时间不同 → 保留逐箱明细并带箱号
    for milestone in ("开船(离港)", "到港"):
        assert labels.count(milestone) == 1, f"{milestone} 应只剩 1 条:{labels}"
    assert len(r.events) < 5 * 7, f"未去重:{len(r.events)}"
    assert labels.count("提重箱出场") == 5, labels
    gate_outs = [e for e in r.events if e.label == "提重箱出场"]
    assert len({e.reference for e in gate_outs}) == 5, [e.reference for e in gate_outs]
    assert MaerskAdapter().detail_url("900000003").endswith("/tracking/900000003")
    print(f"PASS 提单号 900000003:{r.status.value} {r.pol}→{r.pod} "
          f"ETD {r.etd} ETA {r.eta} | {r.vessel_voyage} | {len(r.containers)} 箱 | {r.message}")


def test_transshipment_900000001() -> None:
    r = _parse("900000001")
    assert r.status == TrackStatus.OK_ARRIVED, r.status
    assert r.pol == "DALIAN(CN)", r.pol
    assert r.pod == "CAUCEDO(DO)", r.pod
    assert r.eta == "2025-07-06 16:00", r.eta
    assert r.vessel_voyage == ("ESL NHAVA SHEVA / 518S → MAERSK EL PALOMAR / 519E → BURGUNDY / 527E"), \
        r.vessel_voyage
    assert "提空箱" in [e.label for e in r.events]
    assert "拆箱" in [e.label for e in r.events]
    print(f"PASS 中转多程 900000001:{r.pol}→{r.pod} ETA {r.eta} | {r.vessel_voyage}")


def test_door_delivery_900000002() -> None:
    """目的地是"客户处"(POOLER),到港事件在卸货港 SAVANNAH —— 走兜底判定。"""
    r = _parse("900000002")
    assert r.status == TrackStatus.OK_ARRIVED, r.status
    assert r.eta.startswith("2025-09-26"), r.eta
    assert "MAERSK ATHABASCA / 533E" in r.vessel_voyage, r.vessel_voyage
    assert "送达客户" in [e.label for e in r.events]
    print(f"PASS 送货到门 900000002:{r.status.value} 到港 {r.eta} | {r.vessel_voyage}")


def _fixture(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def test_in_transit_variants() -> None:
    """在途分支:真实 fixtures 都是已完结的票,这里在真实数据上"剪掉"后段事件来构造在途态。

    · 剪掉卸货港之后的动作(提货/送达/还箱)→ 只剩"到港(实际)"却没有后段 → 不该硬给到港时间
    · 把最后一程到港标成 EXPECTED(官网在途票的写法)→ 应报"预计到港"且事件标注"(预计)"
    """
    adapter = MaerskAdapter()

    # ① 实际到港但后段无动作 → 不给 ETA(避免把中转港/未确认的到港当成最终到港)
    d = _fixture("900000002")
    for c in d["containers"]:
        for loc in c["locations"]:
            loc["events"] = [e for e in loc["events"]
                             if e["activity"] not in ("GATE-OUT", "CUSTOMER_GATE_IN", "CONTAINER RETURN")]
    r = adapter._parse(d, "900000002")
    assert r.status == TrackStatus.NO_ARRIVAL, f"{r.status.value} / {r.message}"
    assert r.eta == "", f"不应给出到港时间: {r.eta}"
    assert "尚未给出" in r.message, r.message
    print(f"PASS 在途(后段无动作):{r.status.value} | {r.message}")

    # ② 最后一程到港为 EXPECTED(在途票的写法)→ 预计到港,事件标注"(预计)"
    d = _fixture("900000002")
    for c in d["containers"]:
        for loc in c["locations"]:
            loc["events"] = [e for e in loc["events"]
                             if e["activity"] not in ("GATE-OUT", "CUSTOMER_GATE_IN", "CONTAINER RETURN")]
            for e in loc["events"]:
                if e["activity"] == "CONTAINER ARRIVAL":
                    e["event_time_type"] = "EXPECTED"
    r2 = adapter._parse(d, "900000002")
    assert r2.status == TrackStatus.OK_SCHEDULED, f"{r2.status.value} / {r2.message}"
    assert r2.eta.startswith("2025-09-26"), r2.eta
    assert any("(预计)" in e.label for e in r2.events), [e.label for e in r2.events]
    print(f"PASS 在途(预计到港):{r2.status.value} ETA {r2.eta}")


@pytest.mark.live
def test_live(live_ids: list[str] | None = None) -> None:
    live_ids = live_ids or ["900000003", "DRYU0000001", "123456789"]
    from tracktool.adapters import QueryRunner, get_adapter

    adapter = get_adapter("maersk")
    assert adapter is not None
    print(f"\n== 在线端到端(浏览器桥,首次会打开 Chrome 窗口)==")
    runner = QueryRunner(adapter, interval=0.5, retries=2)
    results = runner.run(live_ids, progress=lambda i, n, t: print(f"  [{i}/{n}] {t}", flush=True))
    for r in results:
        print(f"  {r.query_id} [{r.status.value}] {r.pol}→{r.pod} ETD {r.etd} ETA {r.eta} "
              f"| {r.vessel_voyage} | {len(r.containers)} 箱 | {r.message}")
    by_id = {r.query_id: r for r in results}
    good = by_id["900000003"]
    assert good.status in (TrackStatus.OK_ARRIVED, TrackStatus.OK_SCHEDULED), \
        f"900000003 查询失败: {good.status.value} / {good.message}"
    assert good.eta, "900000003 应有到港时间"
    assert any(c.number == "DRYU0000001" for c in good.containers), [c.number for c in good.containers]
    cntr = by_id["DRYU0000001"]
    assert cntr.status in (TrackStatus.OK_ARRIVED, TrackStatus.OK_SCHEDULED), \
        f"箱号查询失败: {cntr.status.value} / {cntr.message}"
    assert "按箱号查询" in cntr.message, cntr.message
    miss = by_id["123456789"]
    assert miss.status == TrackStatus.NOT_FOUND, miss.status
    print("PASS 在线:提单号 / 箱号 / 不存在的单号 三种输入行为均正确")


def main() -> int:
    test_router()
    test_bl_900000003()
    test_transshipment_900000001()
    test_door_delivery_900000002()
    test_in_transit_variants()
    if "--live" in sys.argv:
        test_live(["900000003", "DRYU0000001", "123456789"])
    print("\nALL MAERSK TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
