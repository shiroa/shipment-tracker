"""以星航运 ZIM 船期(按船名 + 航次)测试。

离线部分用 tests/fixtures/zim/ 里从官网接口抓回来的真实响应驱动解析器;
在线部分走完整链路(纯 HTTP,两次调用:船名→船代码→航次→挂靠港)。

用法:
  .venv\\Scripts\\python tests/test_zim_schedule.py            # 离线 + 在线
  .venv\\Scripts\\python tests/test_zim_schedule.py --offline  # 只跑离线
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

from tracktool.export import (SCHEDULE_COLUMNS, default_voyage_filename,     # noqa: E402
                              export_voyage_csv, export_voyage_excel, port_call_row)
from tracktool.models import ScheduleStatus, VesselRef                       # noqa: E402
from tracktool.vessels import SCHEDULE_ADAPTERS, NoSuchVoyage, get_schedule_adapter  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "zim"
ADAPTER = get_schedule_adapter("zim")
assert ADAPTER is not None


def _load(name: str) -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_registry() -> None:
    assert SCHEDULE_ADAPTERS, "船期数据源注册表为空"
    assert ADAPTER.key == "zim"
    # 注意:example_voyage 故意留空 —— 航次会随时间过期(留空=当前航次,永远可用),格式提示在 voyage_hint
    assert ADAPTER.example_vessel and ADAPTER.voyage_hint
    assert "船名" in ADAPTER.help_text
    print(f"PASS 注册表:{ADAPTER.display_name}(示例 {ADAPTER.example_vessel};航次提示:{ADAPTER.voyage_hint})")


def test_vessel_search_offline() -> None:
    v1 = ADAPTER._vessels(_load("vessel_search_ZIMOPAL.json"))
    assert [(v.name, v.code) for v in v1] == [("ZIM Opal", "ZO4")], v1
    v2 = ADAPTER._vessels(_load("vessel_search_ZO4.json"))
    assert v2 and v2[0].code == "ZO4", v2
    v3 = ADAPTER._vessels(_load("vessel_search_none.json"))
    assert v3 == [], v3
    assert str(VesselRef("ZO4", "Zim Opal")) == "Zim Opal (ZO4)"
    print("PASS 船名搜索解析:名称/代码/空结果三种真实响应都对")


def test_parse_schedule_offline() -> None:
    ref = VesselRef(code="ZO4", name="Zim Opal")
    rec = ADAPTER.parse_voyage("ZIM OPAL", "12", ref, _load("schedule_ZO4_12.json"))
    assert rec.status == ScheduleStatus.OK
    assert rec.vessel_name == "ZIM OPAL" and rec.vessel_code == "ZO4", rec.vessel_name
    assert rec.imo == "9967988", rec.imo
    assert rec.service.startswith("ZCP"), rec.service
    assert rec.voyage_no == "12" and rec.current_voyage == "12"
    assert rec.available_voyages == ["11", "12", "13"], rec.available_voyages
    assert len(rec.port_calls) == 12, len(rec.port_calls)

    first, shanghai = rec.port_calls[0], next(c for c in rec.port_calls if "SHANGHAI" in c.port_name)
    assert first.port_name.startswith("QINGDAO"), first.port_name
    assert first.arrival == "2026-09-10 14:48" and first.departure == "2026-09-12 09:42", first
    assert first.doc_closing == "2026-09-08 09:57", first.doc_closing
    # 与 tracking 交叉验证:ZIMUTST0000001 的 Current ETA 2026-09-13 21:30
    assert shanghai.arrival == "2026-09-13 21:30", shanghai.arrival
    assert shanghai.port_code == "CNSNH" and shanghai.voyage_no == "12"
    assert "挂靠港 12 个" in rec.message and "首港" in rec.message, rec.message
    print(f"PASS 船期解析:{rec.summary()}")
    print(f"     上海到港 {shanghai.arrival}(与提单 tracking 的 Current ETA 一致)")


def test_current_voyage_and_notfound_offline() -> None:
    ref = VesselRef(code="ZO4", name="Zim Opal")
    rec = ADAPTER.parse_voyage("ZIM OPAL", "", ref, _load("schedule_ZO4_current.json"))
    assert rec.status == ScheduleStatus.OK and rec.current_voyage == "11", rec.current_voyage
    assert rec.voyage_no == "11", rec.voyage_no          # 航次留空 → 用当前航次回填
    assert "当前航次" in rec.message, rec.message

    try:
        ADAPTER.parse_voyage("ZIM OPAL", "999", ref, _load("schedule_notfound_ZO4_999.json"))
        raise AssertionError("不存在的航次应当抛 NoSuchVoyage")
    except NoSuchVoyage as e:
        assert "没有船期数据" in str(e), str(e)
    print("PASS 当前航次回填 + 查无航次识别(200+空 items 的真实形状)")


def test_export_offline() -> None:
    ref = VesselRef(code="ZO4", name="Zim Opal")
    rec = ADAPTER.parse_voyage("ZIM OPAL", "12", ref, _load("schedule_ZO4_12.json"))
    row = port_call_row(rec.port_calls[0])
    assert len(row) == len(SCHEDULE_COLUMNS), (len(row), len(SCHEDULE_COLUMNS))
    x = export_voyage_excel(rec, default_voyage_filename(rec, "xlsx"))
    c = export_voyage_csv(rec, default_voyage_filename(rec, "csv"))
    assert x.exists() and x.stat().st_size > 3000, x
    assert c.exists() and "挂靠港" in c.read_text(encoding="utf-8-sig"), c
    print(f"PASS 导出:Excel {x.name} / CSV {c.name}")


def main() -> int:
    test_registry()
    test_vessel_search_offline()
    test_parse_schedule_offline()
    test_current_voyage_and_notfound_offline()
    test_export_offline()

    if "--offline" not in sys.argv:
        from tracktool.vessels import ScheduleRunner
        print("\n== 在线实查(纯 HTTP:船名→船代码→航次→挂靠港)==")
        # ⚠️ 航次会随时间前进(实测 11/12/13 → 之后会变),所以先问当前可查航次,再拿它去查
        base = ScheduleRunner(ADAPTER).run("ZIM OPAL", "")
        assert base.status == ScheduleStatus.OK and base.available_voyages, base.message
        avail = base.available_voyages
        print(f"  当前航次 {base.voyage_no or base.current_voyage};该船可查航次 {avail}")
        for vessel, voy, why in (("ZIM OPAL", base.current_voyage or avail[0], "指定航次(取当前)"),
                                 ("ZIM OPAL", "", "留空=当前航次"),
                                 ("ZO4", avail[0], "直接给船代码"),
                                 ("NOSUCH SHIP", "1", "不存在的船"),
                                 ("ZIM OPAL", "999", "不存在的航次"),
                                 ("ZIM OPAL", "11W", "非整数航次")):
            rec = ScheduleRunner(ADAPTER).run(vessel, voy)
            print(f"  {why:14s} [{rec.status.value}] 船={rec.vessel_name or '-':9s} "
                  f"航次={rec.voyage_no or '-'} 挂靠港={len(rec.port_calls):2d} | {rec.message[:62]}")
            if why == "指定航次(取当前)":
                # 与提单跟踪的交叉验证在离线 fixtures 里做(航次/ETA 会漂移,这里只断言结构)
                assert rec.status == ScheduleStatus.OK and len(rec.port_calls) >= 5
            elif why == "留空=当前航次":
                assert rec.status == ScheduleStatus.OK and rec.voyage_no == rec.current_voyage
            elif why == "直接给船代码":
                assert rec.status == ScheduleStatus.OK and rec.vessel_code == "ZO4"
            elif why == "不存在的船":
                assert rec.status == ScheduleStatus.NOT_FOUND, rec.message
            elif why == "不存在的航次":
                assert rec.status == ScheduleStatus.NOT_FOUND, rec.message
            else:
                assert rec.status == ScheduleStatus.ERROR and "整数" in rec.message, rec.message
        print("PASS 在线:指定航次 / 当前航次 / 船代码 / 三种错误路径 均符合预期")

    print("\nALL ZIM SCHEDULE TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
