"""适配器层端到端测试:批量查询 16 个 SNKO 提单号并导出 Excel/CSV。

用法: .venv\\Scripts\\python tests/test_adapters.py
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Windows GBK 控制台直接输出 UTF-8 中文
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from tracktool import export as exp
from tracktool.adapters import ADAPTERS, QueryRunner
from tracktool.models import TrackStatus

IDS = [
    "SNKO000000000004",
    "SNKO000000000003",
    "SNKO000000000008",
    "SNKO000000000009",
    "SNKO000000000001",
    "SNKO000000000010",
    "SNKO000000000013",
    "SNKO000000000014",
    "SNKO000000000015",
    "SNKO000000000016",
    "SNKO000000000011",
    "SNKO000000000017",
    "SNKO000000000005",
    "SNKO000000000012",
    "SNKO000000000018",
    "SNKO000000000002",
]


def main() -> int:
    adapter = ADAPTERS[0]
    print(f"数据源: {adapter.display_name}")
    runner = QueryRunner(adapter, interval=0.5, retries=3)

    def progress(done, total, text):
        print(f"  [{done}/{total}] {text}", flush=True)

    results = runner.run(IDS, progress=progress)

    fail = 0
    for r in results:
        flag = "OK " if r.status in (TrackStatus.OK_ARRIVED, TrackStatus.OK_SCHEDULED) else "!! "
        if r.status == TrackStatus.ERROR:
            fail += 1
        print(f"{flag} {r.query_id}  [{r.status.value}] {r.vessel_voyage} | ETD {r.etd} | ETA {r.eta} | {r.pod} | {r.message}")

    out_dir = Path(__file__).resolve().parents[1] / "output"
    out_dir.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    x = exp.export_excel(results, out_dir / f"test_eta_{ts}.xlsx")
    c = exp.export_csv(results, out_dir / f"test_eta_{ts}.csv")
    print(f"\n导出: {x}")
    print(f"导出: {c}")
    print(f"\n汇总: 共 {len(results)} 票, 失败 {fail} 票")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
