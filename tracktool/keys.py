"""第三方前端键读取。

本仓库不分发船公司网站前端使用的订阅键或 Consumer-Key。运行前由使用者通过
环境变量提供（也可由调用方显式传入）；缺失时由各适配器给出明确提示。

环境变量：
- TRACKTOOL_ZIM_SUBSCRIPTION_KEY：ZIM 官网追踪与船期接口的 subscription-key（必需）；
- TRACKTOOL_MAERSK_CONSUMER_KEY：马士基追踪接口的 Consumer-Key（可选；未配置时
  适配器默认通过本机浏览器捕获官网页面自己发出的请求）。
"""
from __future__ import annotations

import os

ZIM_KEY_ENV = "TRACKTOOL_ZIM_SUBSCRIPTION_KEY"
MAERSK_KEY_ENV = "TRACKTOOL_MAERSK_CONSUMER_KEY"


def _clean(value: str | None) -> str:
    return (value or "").strip()


def zim_subscription_key(explicit: str = "") -> str:
    """显式传入优先，其次读取环境变量；都没有时返回空串。"""
    return _clean(explicit) or _clean(os.environ.get(ZIM_KEY_ENV))


def maersk_consumer_key(explicit: str = "") -> str:
    """显式传入优先，其次读取环境变量；都没有时返回空串。"""
    return _clean(explicit) or _clean(os.environ.get(MAERSK_KEY_ENV))
