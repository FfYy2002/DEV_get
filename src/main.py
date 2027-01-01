"""Command-line entry point for the DEV Community gray-literature retrieval."""

from __future__ import annotations

import logging
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from .article_export import ArticleExportResult, export_articles
from .audit_export import export_audit_package
from .dev_api import ForemClient
from .excel_export import export_excel
from .retrieval import WORKSHEET_NAMES, ArticleFailure, run_retrieval
from .validation import ValidationError, validate_outputs

DELTA_START = date(2026, 7, 15)
DELTA_END = date(2026, 12, 31)

OUTPUT_DIR = Path("output_2026_12_delta")
EXCEL_PATH = OUTPUT_DIR / "DEV_retrieval_2026-07-15_to_2026-12-31.xlsx"
LOG_PATH = OUTPUT_DIR / "dev_retrieval.log"

def load_existing_article_ids(raw_dir: Path) -> set[int]:
    if not raw_dir.exists():
        return set()
    ids: set[int] = set()
    for path in raw_dir.glob("article_*.json"):
        stem_id = path.stem.removeprefix("article_")
        if stem_id.isdigit():
            ids.add(int(stem_id))
    return ids

def main() -> int:
    if sys.version_info < (3, 11):
        print("Python 3.11 or higher is required.", file=sys.stderr)
        return 2

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    configure_logging()

    started_at = datetime.now(timezone.utc).isoformat()
    client = ForemClient()
    retrieval_result = run_retrieval(
        client,
        text_search_mode="api_results",
        published_after=DELTA_START,
        published_before=DELTA_END,
    )
    excel_path = export_excel(retrieval_result.sheets, EXCEL_PATH)
    export_result = export_articles(retrieval_result.full_articles, OUTPUT_DIR)
    all_failures = retrieval_result.failures + export_result.failures
    finished_at = datetime.now(timezone.utc).isoformat()
    export_audit_package(
        OUTPUT_DIR,
        retrieval_result.sheets,
        retrieval_result.full_articles,
        export_result,
        all_failures,
        client.request_log,
        started_at,
        finished_at,
        text_search_mode="api_results",
    )

    try:
        validate_outputs(excel_path, retrieval_result.sheets, export_result)
    except ValidationError as exc:
        print_summary(excel_path, retrieval_result.sheets, export_result, all_failures)
        print("\nVALIDATION FAILED:", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        return 1

    print_summary(excel_path, retrieval_result.sheets, export_result, all_failures)
    return 0


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
        handlers=[
            logging.FileHandler(LOG_PATH, encoding="utf-8"),
            logging.StreamHandler(sys.stderr),
        ],
    )


def print_summary(
    excel_path: Path,
    sheets: dict[str, list],
    export_result: ArticleExportResult,
    failures: list[ArticleFailure],
) -> None:
    unique_article_ids = {
        record.article_id
        for records in sheets.values()
        for record in records
        if record.article_id is not None
    }

    print(f"Excel file: {excel_path}")
    print("Worksheet article counts:")
    for sheet_name in WORKSHEET_NAMES:
        print(f"  {sheet_name}: {len(sheets.get(sheet_name, []))}")
    print(f"Unique article total: {len(unique_article_ids)}")
    print(f"PDF success count: {export_result.pdf_success_count}")
    print(f"Failure count: {len(failures)}")
    if failures:
        print("Failures:")
        for failure in failures:
            article = failure.article_id if failure.article_id is not None else "N/A"
            url = failure.url or ""
            print(f"  article={article} stage={failure.stage} url={url} reason={failure.reason}")


if __name__ == "__main__":
    raise SystemExit(main())
