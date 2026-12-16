"""赫伯罗特船期(按船名 + 航次)测试。

离线:用 tests/fixtures/hapag_lloyd/ 里脱敏后的页面样本驱动解析器(不开浏览器);
在线:走完整浏览器桥链路(打开官网 → 完成站点校验 → 读 ExtJS store → 回发 → 解析)。

用法:
  .venv\\Scripts\\python tests/test_hapag_schedule.py            # 离线 + 在线(会弹 Chrome)
  .venv\\Scripts\\python tests/test_hapag_schedule.py --offline  # 只跑离线
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:                                        # noqa: BLE001
    pass

from tracktool.export import SCHEDULE_COLUMNS, export_voyage_excel, port_call_row   # noqa: E402
from tracktool.models import ScheduleStatus, VesselRef                              # noqa: E402
from tracktool.vessels import (NoSuchVessel, NoSuchVoyage, SCHEDULE_ADAPTERS,       # noqa: E402
                               ScheduleRunner, get_schedule_adapter)
from tracktool.vessels.hapag_schedule import parse_port_calls, parse_voyages        # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "hapag_lloyd" / "hapag_schedule_ROTTERDAM_EXPRESS.html"
ADAPTER = get_schedule_adapter("hapag_lloyd")
VESSEL = "ROTTERDAM EXPRESS"
REF = VesselRef(code="717", name=VESSEL)


def test_registry() -> None:
    assert ADAPTER is not None and ADAPTER.key == "hapag_lloyd"
    assert ADAPTER.uses_browser is True, "赫伯罗特船期必须声明 uses_browser(界面要提示弹 Chrome)"
    assert any("Chrome" in ADAPTER.help_text for _ in [0])
    keys = [a.key for a in SCHEDULE_ADAPTERS]
    assert keys[-1] == "hapag_lloyd", f"浏览器型源应排在最后(下拉顺序):{keys}"
    print(f"PASS 注册表:{len(SCHEDULE_ADAPTERS)} 个船期源 → {keys}")


def test_parse_offline() -> None:
    html = FIX.read_text(encoding="utf-8", errors="replace")
    voyages = parse_voyages(html)
    assert [v["voyage"] for v in voyages] == ["630E", "637W", "644E", "652W", "706E"], voyages
    assert voyages[0]["internal"] == "682296" and voyages[0]["service"] == "NE2", voyages[0]

    calls = parse_port_calls(html)
    assert len(calls) == 38, len(calls)
    groups: dict[str, int] = {}
    for c in calls:
        groups[c["internal"]] = groups.get(c["internal"], 0) + 1
    assert groups == {"682296": 8, "689018": 7, "689016": 8, "212492": 7, "212491": 8}, groups
    # 加粗(class="strong")= 最新靠泊港:上海 2026-09-25 00:37
    latest = [c for c in calls if c["latest"]]
    assert latest, '没识别出「最新靠泊」标记'
    assert any(c["port"] == "SHANGHAI" and c["arr_date"] == "2026-09-25" for c in latest), latest
    print(f"PASS 解析:航次表 {len(voyages)} 条、挂靠港 {len(calls)} 行、最新靠泊标记 {len(latest)} 处")


def test_build_record_offline() -> None:
    html = FIX.read_text(encoding="utf-8", errors="replace")
    rec = ADAPTER.build_record(VESSEL, "630E", REF, html)
    assert rec.status == ScheduleStatus.OK
    assert rec.vessel_name == VESSEL and rec.service == "NE2" and rec.voyage_no == "630E"
    assert rec.available_voyages == ["630E", "637W", "644E", "652W", "706E"], rec.available_voyages
    assert len(rec.port_calls) == 8, len(rec.port_calls)
    sh = rec.port_calls[-1]
    assert sh.port_name == "SHANGHAI" and sh.arrival == "2026-09-25 00:37 (实际)", sh.arrival
    assert sh.departure == "2026-09-28 03:30 (预计)", sh.departure
    assert sh.remark == "最新靠泊", sh.remark
    assert rec.port_calls[0].arrival == "2026-07-18 06:12 (实际)"
    assert "可查航次" in rec.message and "630E" in rec.message

    # 按"内部航次号"也能查(官网表里按内部号分组)
    rec2 = ADAPTER.build_record(VESSEL, "682296", REF, html)
    assert rec2.voyage_no == "630E" and len(rec2.port_calls) == 8

    # 不指定航次 → 取第一个航次并说明
    rec3 = ADAPTER.build_record(VESSEL, "", REF, html)
    assert rec3.voyage_no == "630E" and "未指定航次" in rec3.message

    # 不存在的航次 → 明确报错并给出可查航次
    try:
        ADAPTER.build_record(VESSEL, "999X", REF, html)
        raise AssertionError("不存在的航次应当抛 NoSuchVoyage")
    except NoSuchVoyage as e:
        assert "630E" in str(e), str(e)

    row = port_call_row(rec.port_calls[0])
    assert len(row) == len(SCHEDULE_COLUMNS)
    x = export_voyage_excel(rec, ROOT / "output" / "_hl_schedule.xlsx")
    assert x.exists() and x.stat().st_size > 3000
    print(f"PASS 组装/导出:{rec.summary()} → {len(rec.port_calls)} 个港次,末港 {sh.port_name} {sh.arrival}")


def test_suggest_cache_offline() -> None:
    # 缓存里没有数据时不报错,只是给不出候选(界面允许直接输入完整船名)
    got = ADAPTER.suggest("XX")
    assert isinstance(got, list)
    print(f"PASS 补全(缓存):当前候选 {len(got)} 条(缓存由在线查询写入)")


def main() -> int:
    test_registry()
    test_parse_offline()
    test_build_record_offline()
    test_suggest_cache_offline()

    if "--offline" not in sys.argv:
        print("\n== 在线实查(浏览器桥:打开官网→完成站点校验→读 store→回发→解析)==")
        # ⚠️ 航次会随时间前进(实测当月页从 630E… 变成 637W…),所以先不指定航次问一次,
        #    拿到"可查航次"后再拿第一个去查 —— 不写死航次号。
        base = ScheduleRunner(ADAPTER).run(VESSEL, "")
        assert base.status == ScheduleStatus.OK, base.message
        print(f"  留空航次 → 航次 {base.voyage_no} | 可查 {base.available_voyages}")
        voyage = base.available_voyages[0] if base.available_voyages else base.voyage_no
        rec = ScheduleRunner(ADAPTER).run(VESSEL, voyage)
        print(f"  [{rec.status.value}] {rec.summary()}")
        print(f"  {rec.message[:160]}")
        for c in rec.port_calls:
            print(f"     {c.seq:2d} {c.port_name:22s} 到 {c.arrival:26s} 离 {c.departure:26s} {c.remark}")
        assert rec.status == ScheduleStatus.OK, rec.message
        assert rec.voyage_no.upper() == voyage.upper(), (rec.voyage_no, voyage)
        assert len(rec.port_calls) >= 3, rec.port_calls
        # 与提单跟踪的交叉验证放在离线 fixtures 里做(实测该票上海到港 = tracking 的 ETA),这里只断言结构
        assert any(c.port_name for c in rec.port_calls)

        # 补全缓存应已写入
        cached = ADAPTER.suggest("ROTTER")
        assert any(v.name == VESSEL for v in cached), f"缓存里应有 {VESSEL}: {cached[:5]}"
        print(f"  ✓ 船名补全缓存已写入:{len(cached)} 条命中 ROTTER*")

        # 不存在的船 → 未查到
        miss = ScheduleRunner(ADAPTER).run("NOSUCH VESSEL XYZ", "1")
        assert miss.status == ScheduleStatus.NOT_FOUND, miss.message
        print(f"  ✓ 不存在的船:{miss.status.value} | {miss.message[:70]}")

        # 不存在的航次 → 未查到
        bad = ScheduleRunner(ADAPTER).run(VESSEL, "999X")
        assert bad.status == ScheduleStatus.NOT_FOUND, bad.message
        print(f"  ✓ 不存在的航次:{bad.status.value} | {bad.message[:80]}")
        print("PASS 在线:指定航次 / 补全缓存 / 两种查无路径 均符合预期")

    print("\nALL HAPAG SCHEDULE TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
