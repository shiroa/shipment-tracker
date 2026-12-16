"""船期数据源注册表:新增一家 = 新建文件继承 BaseScheduleAdapter 后在此注册。"""
from __future__ import annotations

from typing import Optional

from .base import (BaseScheduleAdapter, NoSuchVessel, NoSuchVoyage, ScheduleError,
                   ScheduleRunner)
from .hapag_schedule import HapagScheduleAdapter
from .kr_schedule import HeungAScheduleAdapter, SinokorScheduleAdapter
from .zim_schedule import ZimScheduleAdapter

__all__ = [
    "SCHEDULE_ADAPTERS",
    "get_schedule_adapter",
    "BaseScheduleAdapter",
    "ScheduleError",
    "NoSuchVessel",
    "NoSuchVoyage",
    "ScheduleRunner",
]

# 有序注册:UI 下拉顺序即此顺序(纯 HTTP 的排前面,浏览器桥的排最后 —— 它会弹 Chrome)
SCHEDULE_ADAPTERS: list[BaseScheduleAdapter] = [
    SinokorScheduleAdapter(),
    HeungAScheduleAdapter(),
    ZimScheduleAdapter(),
    HapagScheduleAdapter(),
]


def get_schedule_adapter(key: str) -> Optional[BaseScheduleAdapter]:
    for a in SCHEDULE_ADAPTERS:
        if a.key == key:
            return a
    return None
