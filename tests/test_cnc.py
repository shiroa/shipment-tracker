"""CNC 数据源注册与路由离线测试；--live 可追加在线实查。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tracktool.adapters import QueryRunner, get_adapter  # noqa: E402
from tracktool.models import TrackStatus  # noqa: E402
from tracktool.router import identify  # noqa: E402


def test_registry_and_router() -> None:
    ad = get_adapter("cnc")
    assert ad is not None and ad.display_name == "CNC（达飞集团）"
    assert identify("CPL0000000") == "cnc"
    assert identify("CPL0000001") == "cnc"
    assert ad.normalize_input(" cpl-0000000 ") == "CPL0000000"
    print("PASS CNC 注册、CPL 自动识别与输入清洗")


def main() -> int:
    test_registry_and_router()
    if "--live" in sys.argv:
        rs = QueryRunner(get_adapter("cnc"), interval=0.5, retries=1).run(
            ["CPL0000000", "CPL0000001"])
        for rec in rs:
            assert rec.status in (TrackStatus.OK_SCHEDULED, TrackStatus.OK_ARRIVED), rec.message
            assert rec.eta and rec.vessel_voyage
            assert "None" not in rec.message
            print(f"PASS 在线 {rec.query_id}:ETA {rec.eta} | {rec.vessel_voyage}")
    print("\nALL CNC TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
