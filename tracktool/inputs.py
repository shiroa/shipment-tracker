"""查询单号的文本解析、清洗与文件读取。"""
from __future__ import annotations

import re
from pathlib import Path

from .router import looks_like_id

_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[\-_.][A-Za-z0-9]+)*")
_SEP_RE = re.compile(r"[\-_.]")


def split_ids(text: str, manual: bool = False) -> list[str]:
    """拆分候选单号;手动选择数据源时把带分隔符的整段交给适配器。"""
    out: list[str] = []
    for word in _WORD_RE.findall(text):
        if _SEP_RE.search(word):
            joined = _SEP_RE.sub("", word)
            if manual or looks_like_id(joined):
                out.append(joined)
                continue
            out.extend(part for part in _SEP_RE.split(word) if part)
        else:
            out.append(word)
    return out


def parse_ids(text: str, adapter=None) -> list[str]:
    """清洗并有序去重;adapter=None 表示自动识别模式。"""
    seen: set[str] = set()
    out: list[str] = []
    for token in split_ids(text, manual=adapter is not None):
        normalized = adapter.normalize_input(token) if adapter is not None else token.upper()
        if normalized and normalized not in seen:
            seen.add(normalized)
            out.append(normalized)
    return out


def read_ids_file(path: str | Path) -> list[str]:
    """读取 xlsx/xlsm、csv 或文本文件的第一列/逐行内容。"""
    path = Path(path)
    out: list[str] = []
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            ws = wb.active
            for row in ws.iter_rows(values_only=True):
                if row and row[0] not in (None, ""):
                    out.append(str(row[0]).strip())
        finally:
            wb.close()
    elif path.suffix.lower() == ".csv":
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        for line in text.splitlines():
            if line.strip():
                out.append(line.split(",")[0].strip().strip('"'))
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if line.strip():
                out.append(line.strip())
    return [x for x in out if x]
