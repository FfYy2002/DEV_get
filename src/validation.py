"""End-of-run validation for the DEV retrieval deliverables."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from openpyxl import load_workbook

from .article_export import ArticleExportResult
from .excel_export import HEADERS
from .retrieval import ArticleRecord, WORKSHEET_NAMES, record_identity_key


class ValidationError(RuntimeError):
    """Raised when generated deliverables violate a hard requirement."""


def validate_outputs(
    excel_path: Path,
    sheets: dict[str, list[ArticleRecord]],
    export_result: ArticleExportResult,
) -> None:
    errors: list[str] = []
    if not excel_path.exists():
        errors.append(f"Excel file does not exist: {excel_path}")
        raise ValidationError("\n".join(errors))

    workbook = load_workbook(excel_path)
    if len(workbook.sheetnames) != 12:
        errors.append(f"Excel workbook must contain exactly 12 worksheets, found {len(workbook.sheetnames)}.")
    if workbook.sheetnames != list(WORKSHEET_NAMES):
        errors.append(f"Worksheet names/order mismatch: {workbook.sheetnames}")

    for sheet_name in WORKSHEET_NAMES:
        if sheet_name not in workbook.sheetnames:
            continue
        worksheet = workbook[sheet_name]
        headers = tuple(cell.value for cell in worksheet[1][:3])
        if headers != HEADERS or worksheet.max_column != 3:
            errors.append(f"{sheet_name}: expected exactly columns {HEADERS}, found {headers}.")

        seen: set[str] = set()
        for record in sheets.get(sheet_name, []):
            key = record_identity_key(record)
            if key in seen:
                errors.append(f"{sheet_name}: duplicate article row detected for {key}.")
            seen.add(key)
            if record.url and not is_http_url(record.url):
                errors.append(f"{sheet_name}: invalid URL {record.url!r}.")

        for row_idx in range(2, worksheet.max_row + 1):
            url = worksheet.cell(row=row_idx, column=3).value
            if url and not is_http_url(str(url)):
                errors.append(f"{sheet_name}: invalid workbook URL at row {row_idx}: {url!r}.")

    expected_article_ids = {
        record.article_id
        for records in sheets.values()
        for record in records
        if record.article_id is not None
    }
    for article_id in sorted(expected_article_ids):
        raw_path = export_result.raw_paths.get(article_id)
        if raw_path is None or not raw_path.exists():
            errors.append(f"Missing raw JSON for article {article_id}.")

    for article_id in sorted(export_result.raw_paths):
        pdf_result = export_result.pdf_results.get(article_id)
        if pdf_result is None or not pdf_result.success or pdf_result.path is None or not pdf_result.path.exists():
            errors.append(f"Missing PDF for successfully fetched article {article_id}.")

    if errors:
        raise ValidationError("\n".join(errors))


def is_http_url(url: str) -> bool:
    parts = urlsplit(url.strip())
    return parts.scheme in {"http", "https"} and bool(parts.netloc)
