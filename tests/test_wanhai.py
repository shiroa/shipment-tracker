"""万海航运 WAN HAI 测试:fixtures 离线解析 + 在线实查。

背景(2026-10 接入):官网 www.wanhai.com 在 Incapsula 后面,纯 HTTP 403;
用真实 Chrome 打开"明细页 GET"即可拿到服务端渲染的结果(查无时页面停在 loading)。

用法:
  .venv\\Scripts\\python tests/test_wanhai.py            # 离线 + 在线(会弹 Chrome)
  .venv\\Scripts\\python tests/test_wanhai.py --offline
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

from tracktool.adapters import QueryRunner, get_adapter                      # noqa: E402
from tracktool.adapters.wanhai import WanhaiAdapter, _norm_date, _status_cn   # noqa: E402
from tracktool.models import TrackStatus                                     # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "wanhai"
ADAPTER = get_adapter("wanhai")
BL = "120GA00001"
BOGUS = "120GA00000"


def test_registry() -> None:
    assert ADAPTER is not None and ADAPTER.key == "wanhai"
    assert ADAPTER.uses_browser is True
    assert "Incapsula" in ADAPTER.help_text or "Chrome" in ADAPTER.help_text
    from tracktool.adapters import ADAPTERS
    assert len(ADAPTERS) == 16, f"适配器应为 16 家,实际 {len(ADAPTERS)}"
    print(f"PASS 注册表:{ADAPTER.display_name}(共 {len(ADAPTERS)} 家)")


def test_helpers() -> None:
    assert _norm_date("2026/10/22") == "2026-10-22"
    assert _norm_date("2026/10/06 18:00") == "2026-10-06 18:00"
    assert _norm_date("2026/10/06 00:00:00") == "2026-10-06 00:00"
    assert _norm_date("2026-10-22") == "2026-10-22"          # 已是规范格式则原样
    assert _status_cn("Laden Ctnr Loaded On Board Vessel.") == "已装船"
    assert _status_cn("Full Import Discharged") == "卸船"
    assert _status_cn("Empty Returned") == "还空箱"
    assert ADAPTER.normalize_input(" 120ga 00001 ") == "120GA00001"
    assert ADAPTER.normalize_input("120-GA-00001") == "120GA00001"
    print("PASS 工具函数:日期归一 / 状态中文化 / 输入清洗")


def test_parse_offline() -> None:
    html = (FIX / "detail_120GA00001.html").read_text(encoding="utf-8", errors="replace")
    rec = ADAPTER._parse(html, BL)
    assert rec.status in (TrackStatus.OK_SCHEDULED, TrackStatus.OK_ARRIVED), rec.status
    assert rec.query_id == BL and rec.source_key == "wanhai"
    assert rec.vessel_voyage == "ZHONG GU DONG HAI / N640", rec.vessel_voyage
    assert rec.pol == "SIHANOUKVILLE (KH)", rec.pol
    assert rec.etd == "2026-10-06", rec.etd
    assert rec.pod == "SHANGHAI (CN)", rec.pod
    assert rec.eta == "2026-10-22", rec.eta
    assert rec.receipt == "SIHANOUKVILLE (KH)"
    assert rec.delivery == "SHANGHAI (CN)"
    assert rec.source_updated_at == "2026-10-20 20:20"
    assert rec.latest_status == "已装船"
    assert rec.latest_event_time == "2026-10-06 18:00"
    assert [c.number for c in rec.containers] == ["WHSU0000001"], rec.containers
    assert "20'" in rec.containers[0].type_size and "WHLW000001" in rec.containers[0].note
    assert "Telex Release" in rec.message and "1 箱" in rec.message, rec.message
    labels = [e.label for e in rec.events]
    assert "已装船" in labels and "预计到港" in labels, labels
    ship = next(e for e in rec.events if e.label == "已装船")
    assert ship.datetime == "2026-10-06 18:00", ship.datetime
    assert ship.location == "SIHANOUKVILLE (KH)", f"装船事件应在装货港:{ship.location}"
    assert rec.detail_url.startswith("https://www.wanhai.com/views/cargo_track_v2/"), rec.detail_url
    print(f"PASS 离线解析:{rec.vessel_voyage} | {rec.pol} → {rec.pod} | ETA {rec.eta} | "
          f"{[c.number for c in rec.containers]} | {len(rec.events)} 条事件")
    print(f"     {rec.message}")


def test_not_found_offline() -> None:
    html = (FIX / "notfound_120GA00000.html").read_text(encoding="utf-8", errors="replace")
    try:
        ADAPTER._parse(html, BOGUS)
        raise AssertionError("查无页应当抛 ParseError")
    except Exception as e:                               # noqa: BLE001
        assert type(e).__name__ == "ParseError", type(e).__name__
    print("PASS 查无页识别(loading 页 → ParseError,在线会更早判为未查到)")


def main() -> int:
    test_registry()
    test_helpers()
    test_parse_offline()
    test_not_found_offline()

    if "--offline" not in sys.argv:
        print("\n== 在线实查(浏览器桥 / Incapsula)==")
        rec = QueryRunner(ADAPTER, interval=0.5, retries=2).run([BL])[0]
        print(f"  {BL} [{rec.status.value}] {rec.vessel_voyage} | {rec.pol} → {rec.pod} "
              f"| ETA {rec.eta}")
        print(f"     箱={[c.number for c in rec.containers]} | {rec.message[:110]}")
        assert rec.status in (TrackStatus.OK_SCHEDULED, TrackStatus.OK_ARRIVED), rec.message
        assert "SHANGHAI" in rec.pod.upper(), rec.pod
        assert rec.eta, "应有预计到港时间"
        assert rec.containers, "应解析出箱号"

        miss = QueryRunner(ADAPTER, interval=0.5, retries=1).run([BOGUS])[0]
        print(f"  {BOGUS} [{miss.status.value}] {miss.message[:90]}")
        assert miss.status == TrackStatus.NOT_FOUND, miss.message
        print("PASS 在线:真实提单号取到港/箱号 + 假单号规范判未查到")
    print("\nALL WAN HAI TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
