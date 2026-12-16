# JSON 系统对接

货物跟踪和船期查询均支持 JSON 导出。JSON 使用 UTF-8 无 BOM、中文不转义、缩进两格，适合直接保存为文件或由其他系统读取。

## 统一外层结构

```json
{
  "schema_version": "1.0",
  "data_type": "tracking",
  "generated_at": "2026-11-16T12:00:00+08:00",
  "count": 1,
  "records": []
}
```

- `schema_version`：对接结构版本。1.0 阶段新增字段保持向后兼容。
- `data_type`：`tracking`（货物跟踪）或 `schedule`（船期）。
- `generated_at`：本机生成文件的时间，带时区偏移。
- `count`：`records` 数量；船期单次查询也为 1。
- `records`：完整记录数组，不使用表格展示文本代替原始字段。

## 货物跟踪记录

每条记录包含 `TrackRecord` 的字段及嵌套数组：

- 概要：单号、来源、状态、船名航次、服务代码、ETD／ETA；
- 地点：收货地、装卸港、港口代码、码头、最终交付地；
- 时间：官网更新时间、是否预计到港；
- `containers`：逐箱信息及备注；
- `events`：事件时间线，保留 `raw_label`；
- `legs`：分段航程及计划／实际到离时间；
- `latest_event`：最后一条实际事件，没有实际事件时为 `null`；
- `latest_status`、`latest_location`、`latest_event_time`：便于消费者直接读取的冗余字段；
- `transshipment_count`：按航段或多程船名航次计算的中转次数；
- `cache_hit`：是否来自进程内缓存，`cache_stored_at` 为缓存写入时间；
- `query_duration_ms`：官网查询与重试耗时，缓存命中为 0；`error_kind` 为最终异常类型。

状态值使用与界面一致的中文枚举，例如“预计到港”“已到港”“无到港事件”“未查到该单”“查询失败”。官网时间字段保留适配器归一化后的字符串；除 `generated_at` 外，不应假设它们带统一时区。

## 船期记录

船期记录包含 `VoyageRecord`、`PortCall` 和船舶资料，`data_type` 为 `schedule`。单条船期记录也放在 `records` 数组中。

## 界面与代码调用

货物跟踪和船期界面均提供 JSON 导出。后续系统也可以直接在 Python 中调用：

```python
from tracktool.export import (
    export_json,
    export_voyage_json,
    tracking_payload,
    voyage_payload,
)

# records 为 list[TrackRecord]
export_json(records, "output/tracking.json")

# 不写文件，直接取得可 JSON 序列化的字典
payload = tracking_payload(records)
```

建议接收方先检查 `schema_version` 和 `data_type`，再处理 `records`；不要依赖 Excel／CSV 的列顺序。导出的业务数据应按本地敏感信息管理，不应提交到公开仓库。
