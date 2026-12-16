"""结果导出:Excel(xlsx) 与 CSV。"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import fields, is_dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .models import ContainerInfo, TrackRecord, TrackStatus, VoyageRecord

# 状态 → 单元格底色(浅色系,适合浅底表)
_STATUS_FILL = {
    TrackStatus.OK_ARRIVED: "C9F0D3",     # 绿
    TrackStatus.OK_SCHEDULED: "FDEBCF",   # 橙黄
    TrackStatus.NO_ARRIVAL: "DDEBF7",     # 蓝
    TrackStatus.NOT_FOUND: "E4E4E4",      # 灰
    TrackStatus.ERROR: "F8D7DA",          # 红
}

_HEADER_FILL = "1F3864"
_HEADER_FONT = "FFFFFF"

_COLUMNS = [
    ("到港时间", 18),
    ("状态", 10),
    ("单号", 20),
    ("承运人", 14),
    ("船名/航次", 24),
    ("航线/航程", 12),
    ("装港", 30),
    ("开船时间", 18),
    ("卸港/到港码头", 30),
    ("箱号", 26),
    ("备注", 30),
]

_EXPORT_COLUMNS = _COLUMNS + [
    ("最新动态", 22),
    ("最新地点", 24),
    ("最新动态时间", 18),
    ("中转次数", 10),
    ("收货地", 24),
    ("最终交付地", 24),
    ("官网更新时间", 18),
]

# 需要自动换行的列(备注文本最长)——按列名取索引,避免列序变化后失效
_WRAP_COL = [c[0] for c in _EXPORT_COLUMNS].index("备注") + 1


def _fmt_time(dt: datetime) -> str:
    return dt.strftime("%Y%m%d_%H%M%S")


def _set_cell_value(cell, value) -> None:
    """写入不可信文本时禁止 Excel 将其识别为公式。"""
    cell.value = value
    if cell.data_type == "f":
        cell.data_type = "s"


def _csv_row(values) -> list:
    """防止 CSV 在 Excel 中打开时执行以公式前缀开头的字段。"""
    safe = []
    for value in values:
        if isinstance(value, str) and value:
            text = value.lstrip(" \t\r\n")
            if text.startswith(("=", "+", "-", "@")):
                value = "'" + value
        safe.append(value)
    return safe


def record_row(rec: TrackRecord) -> list[str]:
    """主结果表的一行,顺序与 _COLUMNS 一致。"""
    cntr = "、".join(c.number for c in rec.containers if c.number) or ""
    return [
        rec.eta,
        rec.status.value,
        rec.query_id,
        rec.source_name or rec.source_key,
        rec.vessel_voyage,
        rec.service,
        rec.pol,
        rec.etd,
        rec.pod,
        cntr,
        rec.message,
    ]


def export_record_row(rec: TrackRecord) -> list[str]:
    """扩展导出行,包含主表之外的追踪字段。"""
    return record_row(rec) + [
        rec.latest_status,
        rec.latest_location,
        rec.latest_event_time,
        str(rec.transshipment_count),
        rec.receipt,
        rec.delivery,
        rec.source_updated_at,
    ]


def export_excel(records: list[TrackRecord], path: str | Path) -> Path:
    """导出带样式的 Excel。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "查询汇总"

    thin = Side(style="thin", color="D0D7E5")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for ci, (name, width) in enumerate(_EXPORT_COLUMNS, start=1):
        c = ws.cell(row=1, column=ci, value=name)
        c.font = Font(bold=True, color=_HEADER_FONT)
        c.fill = PatternFill("solid", fgColor=_HEADER_FILL)
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border
        ws.column_dimensions[get_column_letter(ci)].width = width
    ws.row_dimensions[1].height = 22

    for ri, rec in enumerate(records, start=2):
        values = export_record_row(rec)
        for ci, v in enumerate(values, start=1):
            c = ws.cell(row=ri, column=ci)
            _set_cell_value(c, v)
            c.border = border
            c.alignment = Alignment(vertical="center", wrap_text=(ci == _WRAP_COL))
        fill = _STATUS_FILL.get(rec.status)
        if fill:
            for ci in range(1, len(values) + 1):
                ws.cell(row=ri, column=ci).fill = PatternFill("solid", fgColor=fill)

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(_EXPORT_COLUMNS))}{len(records) + 1}"
    wb.save(path)
    return path


def export_csv(records: list[TrackRecord], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([c[0] for c in _EXPORT_COLUMNS])
        for rec in records:
            w.writerow(_csv_row(export_record_row(rec)))
    return path


def default_filename(prefix: str = "查询汇总") -> Path:
    out = Path(__file__).resolve().parent.parent / "output"
    out.mkdir(exist_ok=True)
    return out / f"{prefix}_{_fmt_time(datetime.now())}.xlsx"


# ======================================================================
# 船期(按船名 + 航次)导出
# ======================================================================

SCHEDULE_COLUMNS = [
    ("序号", 6),
    ("挂靠港", 24),
    ("港口代码", 11),
    ("码头 / 堆场", 30),
    ("到港", 18),
    ("靠泊", 18),
    ("离港", 18),
    ("单证截止", 18),
    ("截港(集装箱)", 18),
    ("VGM 截止", 18),
    ("最早进场", 18),
    ("航次", 8),
    ("航向", 6),
    ("备注", 20),
]


def port_call_row(call) -> list[str]:
    """一个挂靠港一行(顺序与 SCHEDULE_COLUMNS 一致)。"""
    return [
        str(call.seq or ""),
        call.port_name,
        call.port_code,
        call.terminal,
        call.arrival,
        call.berth,
        call.departure,
        call.doc_closing,
        call.container_closing,
        call.vgm_closing,
        call.first_gate_in,
        call.voyage_no,
        call.direction,
        call.remark,
    ]


def voyage_summary_lines(rec: VoyageRecord) -> list[str]:
    """船期结果头部的两行概要(Excel 与 CSV 共用)。"""
    title = rec.summary() or f"{rec.query_vessel} {rec.query_voyage}".strip()
    bits = [f"数据源 {rec.source_name or rec.source_key}"]
    if rec.available_voyages:
        bits.append("可查航次 " + "/".join(rec.available_voyages))
    if rec.call_sign:
        bits.append(f"呼号 {rec.call_sign}")
    if rec.flag:
        bits.append(f"船旗 {rec.flag}")
    if rec.built:
        bits.append(f"建造 {rec.built}")
    if rec.next_voyage:
        bits.append(f"下一航次 {rec.next_voyage}")
    if rec.message:
        bits.append(rec.message)
    return [title, " · ".join(bits)]


def export_voyage_excel(rec: VoyageRecord, path: str | Path) -> Path:
    """导出船期(带样式的 Excel:顶部概要 + 挂靠港表)。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "船期"

    thin = Side(style="thin", color="D0D7E5")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    lines = voyage_summary_lines(rec)
    c = ws.cell(row=1, column=1)
    _set_cell_value(c, lines[0])
    c.font = Font(bold=True, size=13, color=_HEADER_FILL)
    c = ws.cell(row=2, column=1)
    _set_cell_value(c, lines[1])
    c.font = Font(size=9, color="44546A")

    head_row = 4
    for ci, (name, width) in enumerate(SCHEDULE_COLUMNS, start=1):
        c = ws.cell(row=head_row, column=ci, value=name)
        c.font = Font(bold=True, color=_HEADER_FONT)
        c.fill = PatternFill("solid", fgColor=_HEADER_FILL)
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border
        ws.column_dimensions[get_column_letter(ci)].width = width
    ws.row_dimensions[head_row].height = 22

    for ri, call in enumerate(rec.port_calls, start=head_row + 1):
        for ci, v in enumerate(port_call_row(call), start=1):
            cell = ws.cell(row=ri, column=ci)
            _set_cell_value(cell, v)
            cell.border = border
            cell.alignment = Alignment(vertical="center",
                                       horizontal="center" if ci in (1, 11, 12) else "left")
        if ri % 2 == 1:                                   # 斑马纹
            for ci in range(1, len(SCHEDULE_COLUMNS) + 1):
                ws.cell(row=ri, column=ci).fill = PatternFill("solid", fgColor="F2F5FA")

    ws.freeze_panes = ws.cell(row=head_row + 1, column=1)
    ws.auto_filter.ref = (f"A{head_row}:"
                          f"{get_column_letter(len(SCHEDULE_COLUMNS))}"
                          f"{head_row + len(rec.port_calls)}")
    wb.save(path)
    return path


def export_voyage_csv(rec: VoyageRecord, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        for line in voyage_summary_lines(rec):
            w.writerow(_csv_row([line]))
        w.writerow([])
        w.writerow([c[0] for c in SCHEDULE_COLUMNS])
        for call in rec.port_calls:
            w.writerow(_csv_row(port_call_row(call)))
    return path


def default_voyage_filename(rec: VoyageRecord, ext: str = "xlsx") -> Path:
    out = Path(__file__).resolve().parent.parent / "output"
    out.mkdir(exist_ok=True)
    safe = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "_",
                  f"{rec.vessel_name or rec.query_vessel}_{rec.voyage_no or rec.query_voyage}")
    return out / f"船期_{safe}_{_fmt_time(datetime.now())}.{ext}"


# ======================================================================
# JSON 系统对接导出
# ======================================================================

JSON_SCHEMA_VERSION = "1.0"


def _json_value(value):
    if isinstance(value, Enum):
        return value.value
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if is_dataclass(value):
        return {f.name: _json_value(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    return str(value)


def _json_envelope(data_type: str, records: list) -> dict:
    return {
        "schema_version": JSON_SCHEMA_VERSION,
        "data_type": data_type,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "count": len(records),
        "records": records,
    }


def tracking_payload(records: list[TrackRecord]) -> dict:
    """货物跟踪对接结构,包含 dataclass 字段和计算后的最新动态。"""
    rows = []
    for rec in records:
        row = _json_value(rec)
        row.update({
            "latest_event": _json_value(rec.latest_event),
            "latest_status": rec.latest_status,
            "latest_location": rec.latest_location,
            "latest_event_time": rec.latest_event_time,
            "transshipment_count": rec.transshipment_count,
        })
        rows.append(row)
    return _json_envelope("tracking", rows)


def voyage_payload(rec: VoyageRecord) -> dict:
    return _json_envelope("schedule", [_json_value(rec)])


def _write_json(payload: dict, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return path


def export_json(records: list[TrackRecord], path: str | Path) -> Path:
    return _write_json(tracking_payload(records), path)


def export_voyage_json(rec: VoyageRecord, path: str | Path) -> Path:
    return _write_json(voyage_payload(rec), path)
