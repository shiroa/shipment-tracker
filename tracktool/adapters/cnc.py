"""CNC（达飞集团）货物跟踪。

CNC 与 CMA CGM 共用集团追踪接口。开发期间已用 CPL 订舱号验证现有达飞
查询与解析链路，因此这里只建立独立的数据源身份，避免自动识别和结果表把
CNC 显示成其他船司。代码中的 CPL0000000、CPL0000001 均为脱敏测试值。
"""
from __future__ import annotations

from .cma_cgm import CmaCgmAdapter


class CncAdapter(CmaCgmAdapter):
    key = "cnc"
    display_name = "CNC（达飞集团）"
    help_text = (
        "支持 CNC 的提单号、订舱号、箱号或参考号（如 CPL0000000）。\n"
        "通过达飞集团公共追踪接口查询；首次会自动打开一次 Chrome，由官网页面完成校验。"
    )
    example_id = "CPL0000000"
    id_pattern_hint = r"^CPL\d{7}$"
