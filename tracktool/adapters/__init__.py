"""适配器注册表:新增数据源 = 新建文件继承 BaseAdapter 后在此注册。"""
from __future__ import annotations

from typing import Optional

from .base import AdapterError, BaseAdapter, NotFoundError, ParseError, QueryRunner
from .cma_cgm import CmaCgmAdapter
from .cnc import CncAdapter
from .cosco import CoscoAdapter
from .evergreen import EvergreenAdapter
from .hapag_lloyd_browser import HapagLloydBrowserAdapter
from .heung_a import HeungAAdapter
from .hmm import HmmAdapter
from .maersk import MaerskAdapter
from .msc import MscAdapter
from .oocl_browser import OoclBrowserAdapter
from .one import OneAdapter
from .sinokor import SinokorAdapter
from .sitc import SitcAdapter
from .yangming import YangMingAdapter
from .zim import ZimAdapter
from .wanhai import WanhaiAdapter
# 备用:赫伯罗特【官方 API】适配器(需企业 API Key,当前个人拿不到,故默认不启用)
# from .hapag_lloyd import HapagLloydApiAdapter
# 备用:东方海外 OOCL【CargoSmart 官方 API】适配器(需 appKey)。官网公开追踪页已由
#       「控制塔 + CargoSmart 滑块验证码」保护,服务端强制 captchaToken,无法免 Key 抓取,
#       详见 oocl.py 顶部实测说明。拿到 appKey 后取消注释,并在 ADAPTERS 里加 OoclAdapter()。
# from .oocl import OoclAdapter

__all__ = [
    "ADAPTERS",
    "get_adapter",
    "AdapterError",
    "BaseAdapter",
    "NotFoundError",
    "ParseError",
    "QueryRunner",
]

# 有序注册:UI 下拉顺序即此顺序
ADAPTERS: list[BaseAdapter] = [
    CoscoAdapter(),
    MscAdapter(),
    CmaCgmAdapter(),
    CncAdapter(),
    MaerskAdapter(),
    SinokorAdapter(),
    SitcAdapter(),
    HeungAAdapter(),
    OneAdapter(),
    YangMingAdapter(),
    EvergreenAdapter(),
    OoclBrowserAdapter(),
    HmmAdapter(),
    HapagLloydBrowserAdapter(),
    ZimAdapter(),
    WanhaiAdapter(),
    # HapagLloydApiAdapter(),
    # OoclAdapter(),          # 备选:拿到 CargoSmart appKey 后可改用官方 API(见 oocl.py)
]


def get_adapter(key: str) -> Optional[BaseAdapter]:
    for a in ADAPTERS:
        if a.key == key:
            return a
    return None
