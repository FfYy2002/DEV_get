"""Excel workbook export for the twelve DEV retrieval sheets."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .retrieval import ArticleRecord, WORKSHEET_NAMES

HEADERS = ("Platform", "Title", "URL")


def export_excel(sheets: dict[str, list[ArticleRecord]], output_path: Path) -> Path:
    return export_records_workbook(WORKSHEET_NAMES, sheets, output_path)


def export_records_workbook(
    sheet_names: tuple[str, ...],
    sheets: dict[str, list[ArticleRecord]],
    output_path: Path,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    default_sheet = workbook.active
    workbook.remove(default_sheet)

    for sheet_name in sheet_names:
        worksheet = workbook.create_sheet(title=sheet_name)
        worksheet.append(list(HEADERS))
        for record in sheets.get(sheet_name, []):
            worksheet.append([record.platform, record.title, record.url])
        _format_worksheet(worksheet)

    workbook.save(output_path)
    return output_path


def _format_worksheet(worksheet) -> None:
    header_fill = PatternFill("solid", fgColor="D9EAF7")
    header_font = Font(bold=True, color="000000")
    for cell in worksheet[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = f"A1:C{max(worksheet.max_row, 1)}"
    worksheet.column_dimensions["A"].width = 12
    worksheet.column_dimensions["B"].width = 72
    worksheet.column_dimensions["C"].width = 92

    for row in worksheet.iter_rows(min_row=2, max_row=worksheet.max_row, min_col=1, max_col=3):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=False)
