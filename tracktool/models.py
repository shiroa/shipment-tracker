"""统一数据模型:所有数据源适配器都返回这些规范化的结构。"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class TrackStatus(str, Enum):
    """一票查询的总体状态(UI 与导出共用)。"""

    OK_ARRIVED = "已到港"            # 到港事件为实际到达
    OK_SCHEDULED = "预计到港"        # 到港事件带 Scheduled
    NO_ARRIVAL = "无到港事件"        # 页面正常但尚未有到港记录
    NOT_FOUND = "未查到该单"          # 站点明确表示无此单
    ERROR = "查询失败"                # 网络 / 解析等异常


@dataclass
class TrackEvent:
    """一条规范化的事件(里程碑)。"""

    label: str                 # 展示名,如 "开船" / "预计到港"
    reference: str             # 关联对象:箱号 / 船名航次 / 单号
    location: str = ""
    datetime: str = ""         # 保留站点原始格式,便于核对
    raw_label: str = ""        # 站点原始标签(用于区分 Arrival / Arrival(Scheduled))


@dataclass
class ContainerInfo:
    number: str = ""
    type_size: str = ""
    qty: int = 0
    coc_soc: str = ""
    full_empty: str = ""
    note: str = ""


@dataclass
class ShipmentLeg:
    """一票货的一段运输航程;时间保留站点原始格式。"""

    seq: int = 0
    vessel_voyage: str = ""
    origin: str = ""
    origin_code: str = ""
    origin_terminal: str = ""
    destination: str = ""
    destination_code: str = ""
    destination_terminal: str = ""
    etd: str = ""
    eta: str = ""
    actual_departure: str = ""
    actual_arrival: str = ""


@dataclass
class TrackRecord:
    """一个单号的完整查询结果(所有适配器统一输出)。"""

    query_id: str                    # 用户输入的单号
    source_key: str                  # 数据源标识
    source_name: str = ""            # 数据源展示名(自动识别路由后用于表格/导出)
    status: TrackStatus = TrackStatus.ERROR
    message: str = ""                # 成功时的附加说明 / 失败原因
    detail_url: str = ""             # 官方核查链接(详情页可点击跳转;由执行器/适配器填充)

    vessel_voyage: str = ""          # 船名 / 航次
    service: str = ""                # 航线服务代码
    receipt: str = ""                # 收货地(可与装货港不同)
    pol: str = ""                    # 装货港
    pol_code: str = ""
    pol_terminal: str = ""
    etd: str = ""                    # 开船时间(站点原始格式)
    pod: str = ""                    # 卸货港
    pod_code: str = ""
    pod_terminal: str = ""
    eta: str = ""                    # 到港时间(站点原始格式)
    delivery: str = ""               # 最终交付地(可与卸货港不同)
    eta_scheduled: Optional[bool] = True   # None=未知
    source_updated_at: str = ""       # 官网声明的数据更新时间
    cache_hit: bool = False           # 是否来自进程内短期缓存
    cache_stored_at: str = ""         # 缓存写入时间(带本地时区)
    query_duration_ms: int = 0        # 官网查询与重试总耗时(缓存命中为 0)
    error_kind: str = ""              # 最终异常类型,便于健康度统计

    containers: list[ContainerInfo] = field(default_factory=list)
    events: list[TrackEvent] = field(default_factory=list)
    legs: list[ShipmentLeg] = field(default_factory=list)

    @property
    def latest_event(self) -> Optional[TrackEvent]:
        """最后一条实际动态;计划/预计事件不算当前动态。"""
        planned = ("预计", "计划", "scheduled", "estimated", "expected")
        for event in reversed(self.events):
            text = f"{event.label} {event.raw_label}".lower()
            if event.datetime and not any(marker in text for marker in planned):
                return event
        return None

    @property
    def latest_status(self) -> str:
        event = self.latest_event
        return event.label if event else ""

    @property
    def latest_location(self) -> str:
        event = self.latest_event
        return event.location if event else ""

    @property
    def latest_event_time(self) -> str:
        event = self.latest_event
        return event.datetime if event else ""

    @property
    def transshipment_count(self) -> int:
        if self.legs:
            return max(0, len(self.legs) - 1)
        return self.vessel_voyage.count(" → ")


# ======================================================================
# 船期(按船名 + 航次查询)用的模型 —— 与"一票货"的 TrackRecord 分开,
# 因为船期是"一条船的挂靠序列",列与语义都不同。
# ======================================================================


class ScheduleStatus(str, Enum):
    """一次船期查询的总体状态。"""

    OK = "查询成功"
    NOT_FOUND = "未查到该航次"        # 船/航次不存在,或该航次无挂靠数据
    ERROR = "查询失败"               # 网络 / 解析等异常


@dataclass
class VesselRef:
    """船名搜索的结果项(船名 + 船公司内部船代码)。"""

    code: str = ""
    name: str = ""

    def __str__(self) -> str:
        return f"{self.name} ({self.code})" if self.code else self.name


@dataclass
class PortCall:
    """一个挂靠港(船期表的一行)。"""

    seq: int = 0
    port_name: str = ""
    port_code: str = ""
    terminal: str = ""              # 码头/堆场
    arrival: str = ""               # 到港
    berth: str = ""                 # 靠泊(部分船司才有,如长锦/兴亚的 Berth 列)
    departure: str = ""             # 离港
    doc_closing: str = ""           # 单证截止
    container_closing: str = ""     # 截港(集装箱截止)
    vgm_closing: str = ""           # VGM 截止
    first_gate_in: str = ""         # 最早进场
    voyage_no: str = ""             # 该港所属航次
    direction: str = ""             # 航向(如 E/W)
    remark: str = ""                # 站点备注(如长锦/兴亚的 Remark 列)


@dataclass
class VoyageRecord:
    """一次"按船名航次查船期"的完整结果。"""

    query_vessel: str = ""           # 用户输入的船名(或船代码)
    query_voyage: str = ""           # 用户输入的航次(可空 = 当前航次)
    source_key: str = ""
    source_name: str = ""
    status: ScheduleStatus = ScheduleStatus.ERROR
    message: str = ""
    detail_url: str = ""             # 官网核查链接

    vessel_name: str = ""
    vessel_code: str = ""
    imo: str = ""
    call_sign: str = ""
    flag: str = ""
    built: str = ""
    service: str = ""                # 航线代码 / 名称
    voyage_no: str = ""
    current_voyage: str = ""
    direction: str = ""
    next_voyage: str = ""
    previous_voyage: str = ""
    available_voyages: list[str] = field(default_factory=list)

    port_calls: list[PortCall] = field(default_factory=list)

    def summary(self) -> str:
        bits = [f"{self.vessel_name}({self.vessel_code})" if self.vessel_code else self.vessel_name,
                f"航次 {self.voyage_no or self.current_voyage}" if (self.voyage_no or self.current_voyage) else "",
                f"IMO {self.imo}" if self.imo else "",
                self.service]
        return " · ".join(x for x in bits if x)
