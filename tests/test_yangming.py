"""阳明海运提单号规则测试。

离线部分:校验"自动识别规则"与官网口径一致(无需联网);
在线部分:用**同一票**的两种写法(带 YMJA 前缀 / 不带前缀)打官网接口,验证两条通路都通。

用法:
  .venv\\Scripts\\python tests/test_yangming.py             # 识别规则 + 在线对照(官网公开接口,无需浏览器)
  .venv\\Scripts\\python tests/test_yangming.py --offline   # 只跑离线识别规则
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from tracktool.adapters import QueryRunner, get_adapter      # noqa: E402
from tracktool.adapters.yangming import YangMingAdapter      # noqa: E402
from tracktool.models import TrackStatus                     # noqa: E402
from tracktool.router import identify                        # noqa: E402

# 官网口径:完整提单号 = YMJA + 1 位字母 + 9 位数字;本体 = 1 位字母 + 9 位数字
FULL = "YMJAN000000000"      # 带前缀(项目里的历史样例)
BODY = "N000000000"          # 不带前缀(官网 Shipment Management 页要求的写法)


def test_identify() -> None:
    cases = {
        FULL: "yang_ming",          # 带前缀
        BODY: "yang_ming",          # 不带前缀的本体
        "YMJAQ000000000": "yang_ming",   # 本体首字母不是 N(旧规则按"月名"猜会漏掉这种)
        "YMLU0000001": "yang_ming",      # 阳明自有箱号
        "900000003": "maersk",           # 9 位纯数字仍归马士基(不被本体的 10 位规则抢走)
        "SNKO000000000001": "sinokor",
        "N67026228": None,               # 9 位,少一位 → 不识别
        "NN000000000": None,             # 11 位,多一位 → 不识别
    }
    for sid, want in cases.items():
        got = identify(sid)
        assert got == want, f"{sid}: 识别为 {got},期望 {want}"
    print(f"PASS 识别规则:带前缀({FULL})与本体({BODY})都识别为阳明;既有规则未受影响")


def test_normalize() -> None:
    a = YangMingAdapter()
    assert a.normalize_input(" ymja n000000000 ") == FULL, a.normalize_input(" ymja n000000000 ")
    assert a.normalize_input("N000000000") == BODY
    assert a.id_pattern_hint                            # 有官方口径的格式提示
    print("PASS 输入清洗:与官网前端一致(去分隔符 + 转大写)")


@pytest.mark.live
def test_live() -> None:
    print("\n== 在线对照:同一票的两种写法(带/不带 YMJA 前缀)==")
    adapter = get_adapter("yang_ming")
    assert adapter is not None
    runner = QueryRunner(adapter, interval=0.5, retries=2)
    results = runner.run([FULL, BODY],
                         progress=lambda i, n, t: print(f"  [{i}/{n}] {t}", flush=True))
    for r in results:
        print(f"  {r.query_id} [{r.status.value}] {r.pol}→{r.pod} ETD {r.etd} ETA {r.eta} "
              f"| {r.vessel_voyage} | {len(r.containers)} 箱")
    by_id = {r.query_id: r for r in results}
    for sid in (FULL, BODY):
        r = by_id[sid]
        assert r.status in (TrackStatus.OK_ARRIVED, TrackStatus.OK_SCHEDULED), \
            f"{sid} 未取到船期: {r.status.value} / {r.message}"
        assert r.eta, f"{sid} 应有到港时间"
    assert by_id[FULL].vessel_voyage == by_id[BODY].vessel_voyage, \
        f"两种写法命中不同票: {by_id[FULL].vessel_voyage} vs {by_id[BODY].vessel_voyage}"
    assert by_id[FULL].eta == by_id[BODY].eta, "两种写法到港时间不一致"
    print("PASS 在线:带前缀与不带前缀命中同一票(与官网提示一致)")


@pytest.mark.live
def test_unknown_format() -> None:
    """官网示例号码 W123456789 只是占位示例,查不到 —— 应报"未查到该单"而不是崩溃。"""
    adapter = get_adapter("yang_ming")
    runner = QueryRunner(adapter, interval=0.3, retries=1)
    rec = runner.run(["W123456789"])[0]
    assert rec.status == TrackStatus.NOT_FOUND, f"{rec.status.value} / {rec.message}"
    print("PASS 不存在的单号:正确报「未查到该单」")


def main() -> int:
    test_identify()
    test_normalize()
    if "--offline" not in sys.argv:
        test_live()
        test_unknown_format()
    print("\nALL YANG MING TESTS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
