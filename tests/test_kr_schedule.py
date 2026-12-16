"""长锦 / 兴亚 船期(按船名 + 航次)测试。

离线:用 tests/fixtures/kr_ebiz/ 里抓回来的真实响应(补全 JSON + 船期页 HTML)驱动解析器;
在线:两家各跑一遍完整链路(补全 → 船期 → 过滤航次)。

用法:
  .venv\\Scripts\\python tests/test_kr_schedule.py            # 离线 + 在线
  .venv\\Scripts\\python tests/test_kr_schedule.py --offline  # 只跑离线
"""
from __future__ import annotations

import re
import sys
from datetime import date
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

FIX = ROOT / "tests" / "fixtures" / "kr_ebiz"
MONTH = date.today().strftime("%Y%m")
# (适配器 key, fixture 前缀, 显示名, 船名, 船代码)
CASES = [
    ("sinokor", "sinokor", "长锦商船 Sinokor 船期", "QINGDAO VOYAGER", "QDVY"),
    ("heung_a", "heunga", "兴亚海运 Heung-A 船期", "LAEM CHABANG VOYAGER", "LCVY"),
]


def _fixture(prefix: str) -> tuple[Path, str]:
    """自动发现最近一期船期 fixture(文件名带月份)。

    ⚠️ 踩过的坑:测试原来用 `date.today()` 拼文件名,跨月后(202609→202610)直接
    FileNotFoundError;而且官网航次也会随月份前进(2606N→2608S…),所以航次不能写死。
    现在:取目录里最新的那份 fixture,并从文件名解析它对应的月份。
    """
    files = [f for f in sorted(FIX.glob(f"{prefix}_schedule_*.html")) if "_empty" not in f.name]
    assert files, f"缺 fixture:{prefix}_schedule_*.html(先跑 research_kr/dump_fixtures.py)"
    latest = files[-1]
    m = re.search(r"_schedule_(\d{6})\.html$", latest.name)
    return latest, (m.group(1) if m else MONTH)


def test_registry() -> None:
    keys = [a.key for a in SCHEDULE_ADAPTERS]
    assert {"zim", "sinokor", "heung_a"} <= set(keys), keys
    for a in SCHEDULE_ADAPTERS:
        assert a.display_name and a.help_text and a.example_vessel
    print(f"PASS 注册表:{len(SCHEDULE_ADAPTERS)} 个船期源 → {keys}")


def test_vsl_list_offline() -> None:
    for key, prefix, _name, vessel, code in CASES:
        ad = get_schedule_adapter(key)
        vs = ad.parse_vsl_list((FIX / f"{prefix}_vsllist.json").read_text(encoding="utf-8"))
        assert vs, f"{key} 补全结果为空"
        hit = [v for v in vs if v.name.upper() == vessel.upper()]
        assert hit and hit[0].code == code, f"{key}: 未从补全里解析出 {vessel}/({code}) → {vs[:5]}"
        print(f"PASS {key} 船名补全解析:{hit[0]}  (共 {len(vs)} 条候选)")


def test_rows_and_record_offline() -> None:
    for key, prefix, name, vessel, code in CASES:
        ad = get_schedule_adapter(key)
        path, month = _fixture(prefix)
        html = path.read_text(encoding="utf-8", errors="replace")
        rows = ad._parse_rows(html)
        assert len(rows) >= 10, f"{key} 船期行太少:{len(rows)}"
        assert all(len(r) >= 10 for r in rows), "行里有缺列"
        # 列序:Vessel/Voyage | Port | Wharf | Arrival | Day | Berth | Day | Departure | Day | Remark
        assert ad._row_vessel(rows[0]).upper() == vessel.upper(), ad._row_vessel(rows[0])
        # 航次从 fixture 里现取(官网航次会随月份前进,写死会过期)
        voyage = ad._row_voyage(rows[0])
        assert voyage, "未能从行里解析出航次"
        voyages = {ad._row_voyage(r) for r in rows}
        assert voyage in voyages, f"{key} 期望航次 {voyage} 不在 {voyages}"

        rec = ad.build_record(vessel, voyage, VesselRef(code=code, name=vessel), rows, month)
        assert rec.status == ScheduleStatus.OK
        assert rec.vessel_code == code and rec.voyage_no == voyage
        assert rec.port_calls and all(c.voyage_no == voyage for c in rec.port_calls)
        assert all(c.arrival and "(" in c.arrival for c in rec.port_calls), "到港应带星期"
        assert all(c.berth for c in rec.port_calls), "靠泊列为空"
        assert rec.detail_url.endswith(f"vsl={code}&yyyymm={month}"), rec.detail_url
        row = port_call_row(rec.port_calls[0])
        assert len(row) == len(SCHEDULE_COLUMNS), (len(row), len(SCHEDULE_COLUMNS))
        x = export_voyage_excel(rec, ROOT / "output" / f"_kr_{key}_schedule.xlsx")
        assert x.exists() and x.stat().st_size > 3000
        print(f"PASS {key} 船期解析/导出({path.name}):{rec.vessel_name}({code}) 航次 {voyage} "
              f"→ {len(rec.port_calls)} 个港次,首港 {rec.port_calls[0].port_name} {rec.port_calls[0].arrival}")

        # 航次不存在 → 明确报"未查到",且提示可查航次
        try:
            ad.build_record(vessel, "9999X", VesselRef(code=code, name=vessel), rows, month)
            raise AssertionError(f"{key} 不存在的航次应当抛 NoSuchVoyage")
        except NoSuchVoyage as e:
            assert "航次" in str(e), str(e)


def test_empty_page_offline() -> None:
    for key, prefix, _name, *_ in CASES:
        ad = get_schedule_adapter(key)
        html = (FIX / f"{prefix}_schedule_empty.html").read_text(encoding="utf-8", errors="replace")
        assert ad._parse_rows(html) == [], f"{key} 空结果页不该解析出行"
    print("PASS 空结果页(不存在的船代码)→ 0 行")


def main() -> int:
    test_registry()
    test_vsl_list_offline()
    test_rows_and_record_offline()
    test_empty_page_offline()

    if "--offline" not in sys.argv:
        print("\n== 在线实查(纯 HTTP:补全 → 船期 → 过滤航次)==")
        for key, prefix, name, vessel, code in CASES:
            ad = get_schedule_adapter(key)
            print(f"  --- {name}")
            guess = ad.search_vessels(vessel[:6], ad.create_session())
            assert guess, f"{key} 在线补全无结果"
            print(f"      补全 {vessel[:6]!r} → {guess[0]} …(共 {len(guess)} 条)")
            # 先不带航次:既验证"全部航次",也顺便问到当前可查航次(官网航次随月份前进,不能写死)
            allrec = ScheduleRunner(ad).run(vessel, "")
            assert allrec.status == ScheduleStatus.OK and allrec.available_voyages, allrec.message
            print(f"      留空航次 → {len(allrec.port_calls)} 个港次,含航次 "
                  f"{'/'.join(allrec.available_voyages)}")
            voyage = allrec.available_voyages[0]
            rec = ScheduleRunner(ad).run(vessel, voyage)
            print(f"      指定航次 {voyage} → [{rec.status.value}] {rec.summary()} | 港次 {len(rec.port_calls)}")
            for c in rec.port_calls[:3]:
                print(f"         {c.seq:2d} {c.port_name:24s} 到 {c.arrival:22s} 靠泊 {c.berth}")
            assert rec.status == ScheduleStatus.OK, rec.message
            assert rec.port_calls and all(c.voyage_no.upper() == voyage for c in rec.port_calls)
            # 不存在的船
            miss = ScheduleRunner(ad).run("NOSUCH VESSEL X", "1")
            assert miss.status == ScheduleStatus.NOT_FOUND, miss.message
        print("PASS 在线:两家补全/全部航次/指定航次(动态取)/不存在的船 均符合预期")

    print("\nALL KR SCHEDULE TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
