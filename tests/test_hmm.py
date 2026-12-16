r"""现代商船 HMM 跟踪测试 —— 重点覆盖「还没开船的票只有订舱摘要」这个已修 bug。

背景(用户报的问题):提单 HDMUTEST00000001 / HDMUTEST00000002
  这两票 ETD 2026-11-18,**货还没走**,官网 Track & Trace 因此只返回
  「Booking Infomation(Booking No./Pre-B/L No./箱型/托运人 + 收发货地)」和
  「Estimated Movement(船名航次/开船/到港)」两组表,**没有** Status Description 移动明细。
  旧代码只认移动明细表,于是等 45 秒后报"结果页未出现跟踪数据",或直接报"官网无此单号记录"
  —— 用户看到的就是"HMM 查不到"。

离线:用 tests/fixtures/hmm/ 里的真实页面;在线:真跑浏览器桥(会弹 Chrome)。

用法:
  .venv\Scripts\python tests/test_hmm.py            # 离线 + 在线(会弹 Chrome)
  .venv\Scripts\python tests/test_hmm.py --offline  # 只跑离线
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

from tracktool.adapters import QueryRunner, get_adapter              # noqa: E402
from tracktool.adapters.hmm import _MARK_BOOKING, HmmAdapter        # noqa: E402
from tracktool.models import TrackStatus                            # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "hmm"
ADAPTER = get_adapter("hmm")
BL_A = "HDMUTEST00000001"        # 用户报的那两票(同一船、同一航次)
BL_B = "HDMUTEST00000002"
BOGUS = "HDMUZZZZ99999999"


def _parse(fixture: str, sid: str):
    return ADAPTER._parse((FIX / fixture).read_text(encoding="utf-8", errors="replace"), sid)


def _check_booking(rec, sid: str) -> None:
    assert rec.status == TrackStatus.OK_SCHEDULED, rec.status
    assert rec.vessel_voyage == "HMM HANBADA 0021W", rec.vessel_voyage
    assert rec.pol == "SHANGHAI,CHINA", rec.pol
    assert rec.pod == "LA SPEZIA, ITALY", rec.pod
    assert rec.etd == "2026-11-18 23:00", rec.etd
    assert rec.eta == "2027-01-09 20:00", rec.eta
    assert rec.eta_scheduled is True
    assert rec.receipt and rec.delivery
    assert rec.latest_event is None, "订舱计划事件不应算作实际最新动态"
    assert "订舱" in rec.message and "尚未开船" in rec.message, rec.message
    labels = [e.label for e in rec.events]
    assert labels == ["开船(装货港)", "到港(卸货港)"], labels
    print(f"PASS 订舱摘要离线:{sid} → {rec.pol} {rec.etd} → {rec.pod} {rec.eta} | {rec.vessel_voyage}")
    print(f"     {rec.message}")


def test_booking_layout_offline() -> None:
    """未开船 → 官网只给订舱摘要,必须解析成"预计到港",不能报查无此单。"""
    _check_booking(_parse("booking_HDMUTEST00000001.html", BL_A), BL_A)


def test_second_booking_offline() -> None:
    _check_booking(_parse("booking_HDMUTEST00000002.html", BL_B), BL_B)


def test_booking_marker_present() -> None:
    """就绪判据必须能认出订舱页(否则 _wait_result 会白等到超时)。"""
    from bs4 import BeautifulSoup
    html = (FIX / "booking_HDMUTEST00000001.html").read_text(encoding="utf-8", errors="replace")
    assert _MARK_BOOKING in html, "订舱页里找不到 Estimated Movement 标志,站点可能改版"
    info = ADAPTER._booking_info(BeautifulSoup(html, "lxml").find_all("table"))
    assert info and info["book"] and info["est"], "订舱三表没解析出来"
    print(f"PASS 就绪判据:{_MARK_BOOKING!r} 在订舱页里存在,订舱表/航程表都取到了")


def test_not_found_stays_not_found() -> None:
    """真·查无此单(结果页 0 张表)仍要判成"未查到该单",别被订舱兜底吞掉。"""
    html = (FIX / "notfound_HDMUZZZZ99999999.html").read_text(encoding="utf-8", errors="replace")
    from tracktool.adapters.base import NotFoundError
    try:
        ADAPTER._parse(html, BOGUS)
    except NotFoundError as e:
        print(f"PASS 查无此单离线:{e}")
        return
    raise AssertionError("0 张表的页面应报 NotFoundError")


def test_rich_layout_untouched() -> None:
    """反例自检:没有订舱表时 _booking_info 必须返回 None,不能把别的页面误认成订舱页。"""
    from bs4 import BeautifulSoup
    html = "<html><body><table><tr><th>Foo</th><th>Bar</th></tr><tr><td>1</td><td>2</td></tr></table></body></html>"
    tables = BeautifulSoup(html, "lxml").find_all("table")
    assert ADAPTER._booking_info(tables) is None
    print("PASS 反例:无关表格不会被认成订舱摘要页")


RICH_HTML = """
<html><body>
<table>
  <tr><td>Date</td><td>Time</td><td>Location</td><td>Status Description</td><td>Mode</td></tr>
  <tr><td>2026-09-01</td><td>10:00</td><td>SHANGHAI</td><td>Vessel Departure from POL</td><td>HMM HANBADA 0021W</td></tr>
  <tr><td>2026-10-01</td><td>08:00</td><td>LA SPEZIA</td><td>Vessel Discharged at POD</td><td>HMM HANBADA 0021W</td></tr>
</table>
<table>
  <tr><td></td><td>Origin</td><td>Loading Port</td><td>T/S Port</td><td>Discharging Port</td><td>Destination</td></tr>
  <tr><td>Location</td><td>SHANGHAI</td><td>SHANGHAI</td><td></td><td>LA SPEZIA</td><td>LA SPEZIA</td></tr>
  <tr><td>Terminal</td><td></td><td>T1</td><td></td><td>T2</td><td></td></tr>
  <tr><td>Arrival(ETB)</td><td></td><td></td><td></td><td>2026-10-01 08:00</td><td>2026-10-01 08:00</td></tr>
  <tr><td>Departure</td><td></td><td>2026-09-01 10:00</td><td></td><td></td><td></td></tr>
</table>
</body></html>
"""


def test_rich_layout_still_parsed() -> None:
    """反例自检:完整的移动明细页(有 Status Description)仍按原逻辑解析,不被订舱兜底抢走。"""
    rec = ADAPTER._parse(RICH_HTML, "HDMUTEST00000003")
    assert rec.status == TrackStatus.OK_ARRIVED, rec.status
    assert rec.pol == "SHANGHAI" and rec.pod.startswith("LA SPEZIA"), (rec.pol, rec.pod)
    assert rec.etd == "2026-09-01 10:00" and rec.eta == "2026-10-01 08:00", (rec.etd, rec.eta)
    assert len(rec.events) == 2, [e.label for e in rec.events]
    print(f"PASS 完整明细页未被兜底影响:{rec.pol} -> {rec.pod} | {[e.label for e in rec.events]}")


def main() -> int:
    test_booking_layout_offline()
    test_second_booking_offline()
    test_booking_marker_present()
    test_not_found_stays_not_found()
    test_rich_layout_untouched()
    test_rich_layout_still_parsed()

    if "--offline" not in sys.argv:
        print("\n== 在线实查(浏览器桥)==")
        recs = QueryRunner(ADAPTER, interval=1.0, retries=2).run([BL_A, BL_B])
        for r in recs:
            print(f"  {r.query_id} [{r.status.value}] {r.pol!r} → {r.pod!r} "
                  f"etd={r.etd!r} eta={r.eta!r} | {r.vessel_voyage} | {r.message[:90]}")
            assert r.status == TrackStatus.OK_SCHEDULED, (r.query_id, r.status, r.message)
            assert r.eta and r.pod, (r.query_id, r.eta, r.pod)
        nf = QueryRunner(ADAPTER, interval=1.0, retries=1).run([BOGUS])[0]
        assert nf.status in (TrackStatus.NOT_FOUND, TrackStatus.NO_ARRIVAL), (nf.status, nf.message)
        print(f"  {BOGUS} [{nf.status.value}] {nf.message[:80]}")
        print("PASS 在线:两票订舱摘要 + 查无此单 都符合预期")
    print("\nALL HMM TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
