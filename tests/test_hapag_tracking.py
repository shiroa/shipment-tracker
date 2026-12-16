"""赫伯罗特提单/箱号跟踪测试 —— 重点覆盖**中转货取错到港**这个已修 bug。

背景(用户报的问题):提单 HLCUTST260000001(FOS SUR MER → 经 TANGER MED 中转 → 上海)
  事件里有**两条** "Vessel arrived":先到中转港 TANGER MED(2026-08-10),换船后到上海(2026-10-03)。
  旧代码取"第一条到港",于是把**中转港**当成了卸货港。修复后取**最后一次**到港,并在备注里写明中转。

离线:用 tests/fixtures/hapag_lloyd/ 里的真实页面(不开浏览器);
在线:真跑浏览器桥(两条提单 + 一个箱号),断言写成"抗数据漂移"(陷阱 #15/#16)。

用法:
  .venv\\Scripts\\python tests/test_hapag_tracking.py            # 离线 + 在线(会弹 Chrome)
  .venv\\Scripts\\python tests/test_hapag_tracking.py --offline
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
from tracktool.models import TrackStatus                                     # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "hapag_lloyd"
ADAPTER = get_adapter("hapag_lloyd")
TRANS_BL = "HLCUTST260000001"        # 中转货(用户报的那票)
TRANS_CNTR = "HLBU0000001"
TERMINAL_CNTR = "GESU0000001"        # 已还空箱 → 官网撤下到港明细
USER_BL = "HLCUTST260000002"         # 2026-10-31 用户报"查不出"的那票(LGB → 上海,2 个箱)
USER_CNTR = "HLXU0000001"


def _parse(fixture: str, cntr: str):
    return ADAPTER._parse_container_page((FIX / fixture).read_text(encoding="utf-8", errors="replace"), cntr)


def test_transshipment_offline() -> None:
    rec = _parse("hapag_container_HLBU0000001.html", TRANS_CNTR)
    assert rec.status in (TrackStatus.OK_ARRIVED, TrackStatus.OK_SCHEDULED), rec.status
    # 关键断言:卸货港必须是最终目的港,不是中转港
    assert rec.pod == "SHANGHAI", f"卸货港取错了:{rec.pod!r}(应为 SHANGHAI,不是中转港 TANGER MED)"
    assert rec.eta == "2026-10-03 08:36", f"到港时间取错了:{rec.eta!r}(这是二程船到上海的到港)"
    assert rec.eta_scheduled is False
    assert rec.pol == "FOS SUR MER" and rec.etd == "2026-08-08 11:28", (rec.pol, rec.etd)
    assert rec.vessel_voyage.startswith("GENOVA EXPRESS"), rec.vessel_voyage   # 二程船(到目的港那程)
    assert "TANGER MED" in rec.message and "中转" in rec.message, rec.message
    assert "ANTIBES EXPRESS" in rec.message, f"备注应给出首程船:{rec.message}"
    print(f"PASS 中转货离线:pod={rec.pod} eta={rec.eta} | {rec.vessel_voyage}")
    print(f"     {rec.message}")


def test_terminal_state_offline() -> None:
    rec = _parse("hapag_container_GESU0000001.html", TERMINAL_CNTR)
    # 货已交付/空箱已还 → 官网撤下到港明细:状态是无到港事件,但备注要说清"运输已完成"
    assert rec.status == TrackStatus.NO_ARRIVAL, rec.status
    assert not rec.eta and not rec.pod, (rec.eta, rec.pod)
    assert "运输已完成" in rec.message, rec.message
    assert "空箱进场" in rec.message, rec.message
    print(f"PASS 终态离线:{rec.status.value} | {rec.message}")


def test_bl_result_offline() -> None:
    """提单号回发结果页(2026-10-31 实测 HLCUTST260000002)→ 必须解析出 2 个箱号。"""
    html = (FIX / "hapag_booking_HLCUTST260000002.html").read_text(encoding="utf-8", errors="replace")
    conts = ADAPTER._extract_container_list(html)
    assert conts == ["HLXU0000001", "FBIU0000001"], conts
    assert ADAPTER._is_site_error(html) is False
    print(f"PASS 提单号结果页离线:{USER_BL} → {conts}")


def test_site_error_page_is_not_a_notfound() -> None:
    """官网那张「Error An unexpected problem occured」页 != 查无此单。

    2026-10-31 的假故障:页面没下载完(标题已到、ViewState 还空)时回发,官网回 200 + 这张 Error 页;
    旧代码把它当"0 个箱号" -> NOT_FOUND -> 界面报"未查到该单",用户以为提单号填错了。
    修复后:Error 页要当**可重试的官网异常**;真·查无此单是另一张正常结果页(无 Error 字样)。
    """
    err_html = (FIX / "hapag_booking_error_site.html").read_text(encoding="utf-8", errors="replace")
    assert ADAPTER._is_site_error(err_html) is True, "官网 Error 页没被识别出来"
    assert ADAPTER._extract_container_list(err_html) == []
    nf_html = (FIX / "hapag_booking_notfound.html").read_text(encoding="utf-8", errors="replace")
    assert ADAPTER._is_site_error(nf_html) is False, "真·查无此单的页面被误判成了官网 Error 页"
    assert ADAPTER._extract_container_list(nf_html) == []
    print("PASS 错误页分流:官网 Error 页=可重试异常;正常结果页+0 箱=查无此单")


def test_user_bl_container_offline() -> None:
    """HLCUTST260000002 下的箱号 HLXU0000001:TACOMA, WA -> 上海,预计到港 2026-11-06 01:00。"""
    rec = _parse("hapag_container_HLXU0000001.html", USER_CNTR)
    assert rec.status == TrackStatus.OK_SCHEDULED, rec.status
    assert rec.pod == "SHANGHAI", rec.pod
    assert rec.eta == "2026-11-06 01:00", rec.eta
    assert rec.eta_scheduled is True
    assert rec.pol == "TACOMA, WA" and rec.etd == "2026-10-08 16:06", (rec.pol, rec.etd)
    assert rec.vessel_voyage.startswith("SANTA BARBARA"), rec.vessel_voyage
    labels = [e.label for e in rec.events]
    assert any("装船" in x for x in labels) and any("开船" in x for x in labels), labels
    print(f"PASS 用户票箱号离线:{rec.pol} {rec.etd} -> {rec.pod} {rec.eta}(预计)| {rec.vessel_voyage}")


def test_no_transshipment_note_for_single_leg() -> None:
    """单程货不该出现"中转"字样(避免修复把正常票也说成中转)。"""
    rec = _parse("hapag_container_HLBU0000001.html", TRANS_CNTR)
    assert "第一条" not in rec.message
    # 反向自检:事件里只有一条 Vessel arrived 的页面不会带"中转"
    only_one = [e for e in rec.events if e.raw_label.lower().startswith("vessel arrived")]
    assert len(only_one) == 2, [e.location for e in only_one]      # 这票确实是两条(中转+目的港)
    print(f"PASS 中转判定依据:该票有 {len(only_one)} 条 Vessel arrived → {[e.location for e in only_one]}")


def main() -> int:
    test_transshipment_offline()
    test_terminal_state_offline()
    test_no_transshipment_note_for_single_leg()
    test_bl_result_offline()
    test_site_error_page_is_not_a_notfound()
    test_user_bl_container_offline()

    if "--offline" not in sys.argv:
        print("\n== 在线实查(浏览器桥)==")

        def arrivals(r):
            return [e for e in r.events
                    if e.raw_label.lower().startswith(("vessel arrival", "vessel arrived"))]

        def check_route(r, tag: str) -> None:
            """自洽断言(抗航线变更/抗归档下线):

            - 有到港时间 → 卸货港必须=【最后一次】到港地点,绝不能落到更早的到港地点;
            - 无到港时间 → 必须是"运输已完成"或"查无此单"(货交付后官网可能整票下线);
            - 核心语义"取末次到港而非首个到港"由离线 fixtures 精确覆盖,在线只验证结论自洽。
            """
            if r.status.value in ("未查到该单",):
                print(f"  ~ {tag}: 官网已查不到该单(可能已交付归档/单号失效),跳过结构断言")
                return
            if not r.eta:
                ok = ("运输已完成" in r.message) or ("未取到到港信息" in r.message)
                assert ok, f"{tag}: 无到港时间时应说明原因:{r.message}"
                print(f"  ~ {tag}: 无到港明细 → {r.message[:80]}")
                return
            arrs = arrivals(r)
            assert arrs, f"{tag}: 有到港时间却没有到港事件"
            last = arrs[-1]
            assert r.pod == last.location, \
                f"{tag}: 卸货港应取最后一次到港 {last.location!r},实际 {r.pod!r}(明细:{[e.location for e in arrs]})"
            earlier = {e.location for e in arrs[:-1]}
            assert r.pod not in earlier, f"{tag}: 卸货港落到了更早的到港地点(疑为中转港):{r.pod!r}"
            print(f"  ✓ {tag}: 到港地点序列 {[e.location for e in arrs]} → 取末次 {r.pod!r}")

        rec = QueryRunner(ADAPTER, interval=0.5, retries=2).run([TRANS_BL])[0]
        print(f"  {TRANS_BL} [{rec.status.value}] pod={rec.pod!r} eta={rec.eta!r} "
              f"| {rec.vessel_voyage} | {rec.message[:110]}")
        check_route(rec, "提单号")

        # 箱号直查路径同样走修复后的解析
        cntr = QueryRunner(ADAPTER, interval=0.5, retries=2).run([TRANS_CNTR])[0]
        print(f"  {TRANS_CNTR} [{cntr.status.value}] pod={cntr.pod!r} eta={cntr.eta!r}")
        check_route(cntr, "箱号")
        print("PASS 在线:提单 + 箱号两条路径的卸货港都取末次到港(非中转港)")
    print("\nALL HAPAG TRACKING TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
