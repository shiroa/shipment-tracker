"""中远海运适配器离线回归：提单查无后进入订舱查询通道。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tracktool.adapters.cosco import CoscoAdapter  # noqa: E402
from tracktool.models import TrackStatus  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "cosco"


def test_booking_fallback() -> None:
    payload = json.loads((FIX / "booking_COAU0000000001.json").read_text(encoding="utf-8"))
    ad = CoscoAdapter()
    calls = []

    def fake_get(_session, url):
        calls.append(url)
        if "/public/booking/containers/" in url:
            return []
        if "/public/booking/" in url:
            return payload
        return {"isbillOfLadingExist": False}

    ad._get_json = fake_get
    rec = ad._query_bill(None, "COAU0000000001")
    assert rec.status == TrackStatus.OK_SCHEDULED
    assert rec.eta == "2026-11-11 19:00"
    assert rec.etd == "2026-11-07 03:00"
    assert rec.vessel_voyage == "BEROLINA C / 016W"
    assert rec.service == "CV2"
    assert rec.receipt and rec.delivery
    assert len(rec.legs) == 1
    assert rec.legs[0].vessel_voyage == "BEROLINA C / 016W"
    assert rec.legs[0].eta == "2026-11-11 19:00"
    assert "按订舱号查询 0000000001" in rec.message
    assert any("/public/booking/0000000001" in u for u in calls)
    assert any("/public/booking/containers/0000000001" in u for u in calls)
    print("PASS 中远订舱 fallback:COAU → 去前缀 → booking 航段/ETA/箱事件接口")


def main() -> int:
    test_booking_fallback()
    print("\nALL COSCO TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
