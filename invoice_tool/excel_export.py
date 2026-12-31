from __future__ import annotations

from collections import Counter
import json
import os
import tempfile
from copy import copy
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import InvoiceRecord

DETAIL_HEADERS = [
    "序号",
    "发票号码",
    "金额",
    "税额",
    "价税合计金额",
    "销售方公司名称",
    "原始文件名",
    "PDF页码",
    "发票代码",
    "开票日期",
    "识别状态",
    "校验结果",
    "图片路径",
    "识别来源",
    "本地初次识别值",
    "识别失败原因",
]


ALIASES = {
    "票号": "发票号码",
    "销售方": "销售方公司名称",
    "销售方名称": "销售方公司名称",
    "价税合计": "价税合计金额",
    "含税金额": "价税合计金额",
    "不含税金额": "金额",
    "日期": "开票日期",
    "文件名": "原始文件名",
    "状态": "识别状态",
}


def _template(book, records):
    sheet = book.worksheets[0]
    header = 0
    columns = {}
    for row in sheet.iter_rows(max_row=min(sheet.max_row, 40), max_col=min(sheet.max_column, 256)):
        mapping = {}
        for c in row:
            name = str(c.value or "").strip().replace(" ", "")
            name = ALIASES.get(name, name)
            if name in DETAIL_HEADERS:
                mapping[c.column] = DETAIL_HEADERS.index(name)
        if 1 in mapping.values() and len(mapping) >= 2:
            header = row[0].row
            columns = mapping
            break
    if not columns:
        raise ValueError("模板首张表前 40 行内须包含“发票号码”和至少一个其他明细字段。")
    for tab in list(book):
        if tab.title in {"发票明细", "异常复核", "处理统计", "OCR原始内容"}:
            tab.title = "模板_" + tab.title
    for offset, record in enumerate(records, 1):
        values = _record_row(record)
        for col, index in columns.items():
            cell = sheet.cell(header + offset, col)
            if cell.value is not None:
                raise ValueError(f"模板的 {cell.coordinate} 已有内容，请先准备空白数据区。")
            if offset > 1 and not cell.has_style:
                cell._style = copy(sheet.cell(header + 1, col)._style)
            cell.value = values[index]
            if isinstance(cell.value, str):
                cell.data_type = "s"
            if index == 1:
                cell.number_format = "@"
            elif index in (2, 3, 4):
                cell.number_format = "0.00"
    book.active = 0
    if sheet.title == "费用台账" and sheet["A1"].value == "  发票台账    /    费用复核":
        sheet.auto_filter.ref = f"A{header}:J{header + len(records)}"


def totals(records):
    return tuple(
        sum((getattr(r, k) or Decimal(0) for r in records if r.status == "成功"), Decimal(0))
        for k in ("amount", "tax", "total")
    )


def export_excel(
    records: list[InvoiceRecord],
    output_path: str | Path,
    *,
    template: str | Path | None = None,
    overwrite=False,
) -> Path:
    destination = Path(output_path)
    if destination.suffix.lower() != ".xlsx":
        raise ValueError("只支持 .xlsx 文件")
    if template and (
        Path(template).resolve() == destination.resolve() or Path(template).suffix.lower() != ".xlsx"
    ):
        raise ValueError("模板必须是独立的 .xlsx 文件，不能覆盖模板本身。")
    if destination.exists() and not overwrite:
        raise FileExistsError("输出文件已存在，请另存或确认覆盖。")
    destination.parent.mkdir(parents=True, exist_ok=True)
    workbook = load_workbook(template, keep_links=False) if template else Workbook()
    if template:
        _template(workbook, records)
    detail = workbook.create_sheet() if template else workbook.active
    detail.title = "发票明细"
    exceptions = workbook.create_sheet("异常复核")
    statistics = workbook.create_sheet("处理统计")
    ocr_content = workbook.create_sheet("OCR原始内容")

    _write_table(detail, DETAIL_HEADERS, [_record_row(item) for item in records])
    exception_records = [item for item in records if item.status != "成功"]
    _write_table(exceptions, DETAIL_HEADERS, [_record_row(item) for item in exception_records])
    ocr_rows = []
    for record in records:
        for sequence, line in enumerate(record.raw_ocr, start=1):
            ocr_rows.append(
                [
                    record.index,
                    record.original_filename,
                    line.get("page_number", record.source_page),
                    sequence,
                    line.get("text", ""),
                    json.dumps(line.get("box", []), ensure_ascii=False, separators=(",", ":")),
                    json.dumps(line.get("layout_box", []), ensure_ascii=False, separators=(",", ":")),
                    line.get("score"),
                    line.get("source", "local OCR"),
                    line.get("coordinate_unit", "pixel"),
                ]
            )
    _write_table(
        ocr_content,
        [
            "序号",
            "原始文件名",
            "PDF页码",
            "OCR行序",
            "OCR原文",
            "原图坐标框",
            "校正版面坐标框",
            "OCR行置信度",
            "文字来源",
            "坐标单位",
        ],
        ocr_rows,
    )

    counts = Counter(item.status for item in records)
    _write_table(
        statistics,
        ["统计项", "数量/内容"],
        [
            ["发票记录数", len(records)],
            ["成功", counts.get("成功", 0)],
            ["待复核", counts.get("待复核", 0)],
            ["失败", counts.get("失败", 0)],
            ["本地处理记录", len(records)],
            ["经用户确认的云端识别", sum(item.cloud_used for item in records)],
            ["人工修正", sum(item.edited for item in records)],
            *[
                [f"成功记录 · {label}", float(value)]
                for label, value in zip(("金额", "税额", "价税合计"), totals(records))
            ],
            ["备注", "空字段保持为空；金额为票面识别值，不以计算值覆盖。"],
        ],
    )
    for row in (9, 10, 11):
        statistics.cell(row, 2).number_format = "#,##0.00"
    statistics.column_dimensions["A"].width = 30
    statistics.column_dimensions["B"].width = 52
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".xlsx", delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        workbook.save(temp)
        if overwrite:
            os.replace(temp, destination)
        else:
            # Create the final name exclusively even if another export won the race.
            if os.name == "nt":
                os.rename(temp, destination)
            else:
                os.link(temp, destination)
    finally:
        workbook.close()
        temp.unlink(missing_ok=True)
    return destination


def _record_row(record: InvoiceRecord) -> list[object]:
    return [
        record.index,
        record.invoice_number or "",
        float(record.amount) if record.amount is not None else None,
        float(record.tax) if record.tax is not None else None,
        float(record.total) if record.total is not None else None,
        record.seller_name or "",
        record.original_filename,
        ",".join(str(page) for page in record.source_pages)
        or (str(record.source_page) if record.source_page else ""),
        record.invoice_code or "",
        record.invoice_date or "",
        record.status,
        "；".join(record.validation_result),
        record.file_path,
        record.recognition_source,
        json.dumps(record.original_extracted_fields, ensure_ascii=False, separators=(",", ":")),
        record.error,
    ]


def _write_table(sheet: object, headers: list[str], rows: list[list[object]]) -> None:
    sheet.append(headers)  # type: ignore[attr-defined]
    for row_number, row in enumerate(rows, 2):
        sheet.append(row)  # type: ignore[attr-defined]
        for col_idx in range(1, len(row) + 1):
            cell = sheet.cell(row_number, col_idx)
            if isinstance(cell.value, str) and cell.value.startswith("="):
                # OCR text and filenames are untrusted input, never formulas.
                cell.data_type = "s"
    sheet.freeze_panes = "A2"  # type: ignore[attr-defined]
    sheet.auto_filter.ref = sheet.dimensions  # type: ignore[attr-defined]
    for cell in sheet[1]:  # type: ignore[index]
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2463A6")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in sheet.iter_rows(min_row=2):  # type: ignore[attr-defined]
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        for column in (3, 4, 5):
            if column <= len(row) and isinstance(row[column - 1].value, (float, int)):
                row[column - 1].number_format = "0.00"
    for column in sheet.columns:  # type: ignore[attr-defined]
        letter = get_column_letter(column[0].column)
        max_length = max(
            (sum(2 if ord(ch) > 127 else 1 for ch in str(cell.value or "")[:64]) for cell in column),
            default=0,
        )
        sheet.column_dimensions[letter].width = min(max(max_length + 2, 12), 48)  # type: ignore[attr-defined]
    sheet.row_dimensions[1].height = 28  # type: ignore[attr-defined]
    if sheet.title in {"发票明细", "异常复核"}:  # type: ignore[attr-defined]
        for row in range(2, sheet.max_row + 1):  # type: ignore[attr-defined]
            path_cell = sheet.cell(row=row, column=13)  # type: ignore[attr-defined]
            path_value = path_cell.value
            if path_value:
                try:
                    path_cell.hyperlink = Path(path_value).resolve().as_uri()
                    path_cell.style = "Hyperlink"
                except (OSError, ValueError):
                    pass


def example_template(path):
    """Write a blank, editable ledger that can be used as the first page of the export."""
    book = Workbook()
    tab = book.active
    tab.title = "费用台账"
    tab.sheet_view.showGridLines = False
    tab.merge_cells("A1:J1")
    tab["A1"] = "  发票台账    /    费用复核"
    tab["A1"].font = Font(name="微软雅黑", size=16, bold=True, color="FFFFFF")
    tab["A1"].alignment = Alignment(vertical="center")
    tab.row_dimensions[1].height = 42
    tab.merge_cells("A2:J2")
    tab["A2"] = "  金额单位为元。请先按识别状态核对异常项，逐笔确认后再入账。"
    tab["A2"].font = Font(name="微软雅黑", size=10, color="476176")
    tab.row_dimensions[2].height = 25
    tab.row_dimensions[3].height = 26
    for i, (title, width) in enumerate(
        zip(
            [
                "序号",
                "开票日期",
                "发票号码",
                "销售方名称",
                "金额",
                "税额",
                "价税合计",
                "状态",
                "文件名",
                "经办备注",
            ],
            [8, 16, 26, 34, 15, 14, 16, 12, 29, 23],
        ),
        1,
    ):
        col = get_column_letter(i)
        tab.column_dimensions[col].width = width
        tab.cell(1, i).fill = PatternFill("solid", fgColor="18334B")
        tab.cell(2, i).fill = PatternFill("solid", fgColor="EAF2F5")
        cells = tab.cell(3, i, title)
        cells.fill = PatternFill("solid", fgColor="00776E")
        cells.font = Font(name="微软雅黑", bold=True, color="FFFFFF")
        cells.alignment = Alignment(horizontal="center", vertical="center")
        data = tab.cell(4, i)
        data.font = Font(name="微软雅黑", size=10, color="18334B")
        data.alignment = Alignment(vertical="center", horizontal="right" if 5 <= i <= 7 else "left", indent=1)
    tab.freeze_panes = "D4"
    tab.sheet_format.defaultRowHeight = 23
    tab.sheet_properties.pageSetUpPr.fitToPage = True
    tab.page_setup.orientation = "landscape"
    tab.page_setup.fitToWidth = 1
    tab.page_setup.fitToHeight = 0
    tab.print_title_rows = "1:3"
    book.save(path)
    book.close()
