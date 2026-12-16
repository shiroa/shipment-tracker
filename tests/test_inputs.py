"""单号文本解析与文件导入的离线回归。"""
from __future__ import annotations

from openpyxl import Workbook

from tracktool.inputs import parse_ids, read_ids_file, split_ids


class UpperAdapter:
    def normalize_input(self, raw: str) -> str:
        return raw.strip().upper()


def test_split_common_delimiters() -> None:
    text = "SNKO000000000001, SNKO000000000010\nSITTKSH0000000;900000003"
    assert split_ids(text) == [
        "SNKO000000000001", "SNKO000000000010", "SITTKSH0000000", "900000003",
    ]


def test_join_known_id_but_not_date() -> None:
    assert split_ids("SNKO-000000000001 2026.09.11") == [
        "SNKO000000000001", "2026", "09", "11",
    ]


def test_manual_mode_leaves_joined_id_to_adapter() -> None:
    assert parse_ids("abc-123, ABC123", adapter=UpperAdapter()) == ["ABC123"]


def test_auto_mode_normalizes_and_deduplicates() -> None:
    text = "snko000000000001, SNKO000000000001\nSNKO000000000010"
    assert parse_ids(text) == ["SNKO000000000001", "SNKO000000000010"]


def test_read_txt_lines(tmp_path) -> None:
    path = tmp_path / "ids.txt"
    path.write_text("SNKO000000000001\n\n  900000003  \n", encoding="utf-8")
    assert read_ids_file(path) == ["SNKO000000000001", "900000003"]


def test_read_csv_first_column_and_bom(tmp_path) -> None:
    path = tmp_path / "ids.csv"
    path.write_text('"SNKO000000000001",备注\n900000003,第二列\n', encoding="utf-8-sig")
    assert read_ids_file(path) == ["SNKO000000000001", "900000003"]


def test_read_xlsx_first_column(tmp_path) -> None:
    path = tmp_path / "ids.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["SNKO000000000001", "不导入第二列"])
    ws.append([None, "空首列跳过"])
    ws.append([900000003, "数字转文本"])
    wb.save(path)
    wb.close()
    assert read_ids_file(path) == ["SNKO000000000001", "900000003"]
