"""地中海航运 MSC 测试:fixtures 离线解析 + 在线实查 + **出口降级(方案 A)**。

背景(用户报 "MSC 接口返回 HTTP 500" 定位出来的):
  同一请求走本地系统代理 → 200;直连 → 500(官网 server-error 页),且必现。
  故适配器现在会在 5xx / 网络失败时自动换另一种出口(直连 ↔ 系统代理)重试一次。

用法:
  .venv\\Scripts\\python tests/test_msc.py            # 离线 + 在线
  .venv\\Scripts\\python tests/test_msc.py --offline  # 只跑离线
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:                                        # noqa: BLE001
    pass

from tracktool.adapters import QueryRunner, get_adapter                      # noqa: E402
from tracktool.adapters.msc import MscAdapter, _label_cn, _norm_dt           # noqa: E402
from tracktool.models import TrackStatus                                     # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "msc"
ADAPTER = get_adapter("msc")
SID = "MEDUXX000000"


def _load(name: str) -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_helpers() -> None:
    assert _norm_dt("22/09/2026 13:00") == "2026-09-22 13:00"
    assert _norm_dt("22/09/2026") == "2026-09-22"
    assert _label_cn("Full Transshipment Discharged") == "中转卸船"
    assert _label_cn("Actual Time of Arrival") == "到港"
    assert _label_cn("Some New Wording") == "Some New Wording"
    assert ADAPTER.normalize_input(" medu xx000000 ") == "MEDUXX000000"
    print("PASS 工具函数:日期/状态词/输入清洗")


def test_parse_offline() -> None:
    rec = ADAPTER._parse(_load("bl_MEDUXX000000.json"), SID)
    assert rec.status in (TrackStatus.OK_ARRIVED, TrackStatus.OK_SCHEDULED,
                          TrackStatus.NO_ARRIVAL), rec.status
    assert rec.query_id == SID and rec.source_key == "msc"
    assert rec.containers, "应解析出箱号"
    assert rec.events, "应解析出事件"
    assert rec.vessel_voyage, "应有船名航次"
    assert rec.receipt and rec.delivery
    assert rec.source_updated_at
    assert any(c.note for c in rec.containers)
    assert "→" in rec.vessel_voyage or " / " in rec.vessel_voyage, rec.vessel_voyage
    print(f"PASS 离线解析:[{rec.status.value}] {rec.summary if False else rec.message[:70]}")
    print(f"     箱={[c.number for c in rec.containers]} 船名航次={rec.vessel_voyage[:60]}")
    print(f"     装港={rec.pol!r} 卸港={rec.pod!r} ETA={rec.eta!r} 事件 {len(rec.events)} 条")


def test_not_found_offline() -> None:
    for name in ("notfound_MEDU000000000.json", "notfound_booking_MEDUXX000000.json",
                 "container_MSKU0000001.json"):
        payload = _load(name)
        assert payload.get("IsSuccess") is False, name
        assert ADAPTER._is_not_found(payload), f"{name} 应判为查无"
    # 已成功的不该被判为查无
    assert not ADAPTER._is_not_found(_load("bl_MEDUXX000000.json"))
    print("PASS 查无识别:3 个真实'查无'响应 + 1 个成功响应")


def test_fallback_plan() -> None:
    """降级计划(不联网):默认必须 .cn 优先;TRACKTOOL_MSC_HOST 可切换主域名。

    顺序 = 主域名(主出口→备出口)→ 备域名(主出口→备出口);第一项即"默认组合"。
    """
    from tracktool.adapters.msc import _HOST_CN, _HOST_COM

    for env, expect_first_host in ((None, _HOST_CN), ("cn", _HOST_CN), ("com", _HOST_COM)):
        for k in ("TRACKTOOL_PROXY_MODE", "TRACKTOOL_PROXY_MSC", "TRACKTOOL_MSC_HOST"):
            os.environ.pop(k, None)
        if env:
            os.environ["TRACKTOOL_MSC_HOST"] = env
        ad = MscAdapter()
        plan = ad._attempt_plan()
        hosts = [h for h, _m in plan]
        modes = [m for _h, m in plan]
        assert hosts[0] == expect_first_host, (env, hosts)
        assert set(hosts) == {_HOST_CN, _HOST_COM}, hosts          # 两个域名互为备份
        assert set(modes) == {"system", "direct"}, modes           # 两种出口都试
        assert len(plan) == 4 and len(set(plan)) == 4, plan        # 4 种组合且不重复
        assert ad.home_url.startswith(_HOST_CN), ad.home_url       # 官网核查链接走中文站

    for k in ("TRACKTOOL_PROXY_MODE", "TRACKTOOL_PROXY_MSC", "TRACKTOOL_MSC_HOST"):
        os.environ.pop(k, None)
    os.environ["TRACKTOOL_PROXY_MSC"] = "direct"                    # 单源出口覆盖也要生效
    assert MscAdapter()._attempt_plan()[0][1] == "direct"
    os.environ.pop("TRACKTOOL_PROXY_MSC", None)
    print("PASS 降级计划:默认 msccargo.cn 优先 → 4 组合(.cn/.com × system/direct);MSC_HOST 可切换")


def test_alphanumeric_booking_fallback() -> None:
    """字母数字混合订舱号也必须在 mode 0 查无后尝试 mode 1。"""
    ad = MscAdapter()
    calls = []
    not_found = _load("notfound_MEDU000000000.json")
    success = _load("bl_MEDUXX000000.json")

    def fake_post(_session, _host, _sid, mode):
        calls.append(mode)
        return not_found if mode == "0" else success

    ad._post = fake_post
    rec = ad.query_one("177IEPBWS00000", object())
    assert calls == ["0", "1"], calls
    assert rec.status in (TrackStatus.OK_ARRIVED, TrackStatus.OK_SCHEDULED,
                          TrackStatus.NO_ARRIVAL)
    print("PASS 字母数字订舱号:mode 0 查无后自动切换 mode 1")


def main() -> int:
    test_helpers()
    test_parse_offline()
    test_not_found_offline()
    test_fallback_plan()
    test_alphanumeric_booking_fallback()

    if "--offline" not in sys.argv:
        print("\n== 在线实查 ==")
        for k in ("TRACKTOOL_PROXY_MODE", "TRACKTOOL_PROXY_MSC", "TRACKTOOL_MSC_HOST"):
            os.environ.pop(k, None)
        # 方案 A 的核心断言:默认打 .cn,应当**一次成功**(不再需要任何降级)
        rec = QueryRunner(get_adapter("msc"), interval=0.5, retries=1).run([SID])[0]
        print(f"  默认(msccargo.cn) [{rec.status.value}] {rec.message[:90]}")
        assert "查询失败" not in rec.status.value, rec.message
        assert "重试成功" not in rec.message, f"默认组合(.cn)应当一次成功,不该触发降级:{rec.message}"

        # 出口降级仍在:.cn 直连本来就通 → 再强制 .com + 直连(实测 500),应自动换到 .com+系统代理
        os.environ["TRACKTOOL_MSC_HOST"] = "com"
        os.environ["TRACKTOOL_PROXY_MODE"] = "direct"
        try:
            rec2 = QueryRunner(get_adapter("msc"), interval=0.5, retries=1).run([SID])[0]
            print(f"  强制 .com+直连 [{rec2.status.value}] {rec2.message[:130]}")
            assert "查询失败" not in rec2.status.value, rec2.message
            assert "重试成功" in rec2.message, f"该组合失败后应自动换组合:{rec2.message}"
        finally:
            os.environ.pop("TRACKTOOL_PROXY_MODE", None)
            os.environ.pop("TRACKTOOL_MSC_HOST", None)

        # 备用域名也能用:.com 作为"强制主域名"时,应一次成功(走系统代理)
        os.environ["TRACKTOOL_MSC_HOST"] = "com"
        try:
            rec3 = QueryRunner(get_adapter("msc"), interval=0.5, retries=1).run([SID])[0]
            print(f"  强制 .com(系统代理) [{rec3.status.value}] {rec3.message[:100]}")
            assert "查询失败" not in rec3.status.value, rec3.message
        finally:
            os.environ.pop("TRACKTOOL_MSC_HOST", None)

        # 用户那台机器的场景:直连(原来是 500 的那条路)。方案 A 后 .cn+直连应**一次成功**
        os.environ["TRACKTOOL_PROXY_MODE"] = "direct"
        try:
            rec4 = QueryRunner(get_adapter("msc"), interval=0.5, retries=1).run([SID])[0]
            print(f"  直连(msccargo.cn) [{rec4.status.value}] {rec4.message[:100]}")
            assert "查询失败" not in rec4.status.value, rec4.message
            assert "重试成功" not in rec4.message, f".cn 直连应一次成功(修复前这里要 500 再降级):{rec4.message}"
        finally:
            os.environ.pop("TRACKTOOL_PROXY_MODE", None)
        print("PASS 在线:默认 .cn 一次成功 + 直连 .cn 一次成功 + .com 备用可用 + 失败自动换组合")
    print("\nALL MSC TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
