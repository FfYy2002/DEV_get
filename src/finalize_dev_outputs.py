"""Finalize DEV outputs from an existing workbook/raw cache."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from openpyxl import load_workbook

from .article_export import ArticleExportResult
from .audit_export import export_audit_package, load_full_articles_from_raw
from .dev_api import ForemAPIError, ForemClient
from .excel_export import export_excel
from .main import EXCEL_PATH, OUTPUT_DIR, configure_logging
from .pdf_export import PDFResult, export_article_pdfs, safe_slug
from .retrieval import WORKSHEET_NAMES, ArticleFailure, ArticleRecord, dedupe_records, worksheet_lookup_names
from .validation import validate_outputs

LOGGER = logging.getLogger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(description="Finalize existing DEV outputs without rerunning search.")
    parser.add_argument(
        "--pdf-limit",
        type=int,
        default=0,
        help="Export at most this many missing PDFs in this invocation. Default exports all missing PDFs.",
    )
    parser.add_argument(
        "--skip-pdf",
        action="store_true",
        help="Only recover missing raw JSON and refresh audit files.",
    )
    parser.add_argument(
        "--pdf-only",
        action="store_true",
        help="Only export missing PDFs from existing raw JSON; skip workbook, audit, and validation.",
    )
    args = parser.parse_args()

    configure_logging()
    started_at = datetime.now(timezone.utc).isoformat()
    failures: list[ArticleFailure] = []
    client = ForemClient()

    if args.pdf_only:
        raw_paths = _raw_article_paths()
        missing_ids = sorted(set(raw_paths) - _existing_pdf_ids())
        if args.pdf_limit > 0:
            missing_ids = missing_ids[: args.pdf_limit]
        missing = _load_raw_articles_by_ids(raw_paths, missing_ids)
        LOGGER.info("Missing PDF articles to export in this PDF-only run: %s", len(missing))
        if missing:
            export_article_pdfs(missing, OUTPUT_DIR / "pdf")
        remaining = len(set(raw_paths) - _existing_pdf_ids())
        print(f"PDF-only run complete. Remaining missing PDFs: {remaining}")
        return 0

    sheets = _read_workbook(EXCEL_PATH)
    full_articles = load_full_articles_from_raw(OUTPUT_DIR)
    _recover_missing_raw_articles(client, sheets, full_articles, failures)
    sheets = _dedupe_sheets(_read_workbook(EXCEL_PATH))
    export_excel(sheets, EXCEL_PATH)

    export_result = _existing_export_result(full_articles)
    if not args.skip_pdf:
        missing = _articles_missing_pdf(full_articles, export_result)
        if args.pdf_limit > 0:
            missing = missing[: args.pdf_limit]
        LOGGER.info("Missing PDF articles to export in this run: %s", len(missing))
        if missing:
            pdf_results = export_article_pdfs(missing, OUTPUT_DIR / "pdf")
            for article in missing:
                article_id = int(article["id"])
                pdf_result = pdf_results.get(article_id)
                if pdf_result is None:
                    pdf_result = PDFResult(article_id, None, False, "PDF export did not return a result.")
                export_result.pdf_results[article_id] = pdf_result
                if not pdf_result.success:
                    failures.append(
                        ArticleFailure(
                            article_id,
                            str(article.get("url") or article.get("canonical_url") or ""),
                            "pdf_export",
                            pdf_result.reason or "PDF export failed.",
                        )
                    )

    export_result = _existing_export_result(full_articles)
    finished_at = datetime.now(timezone.utc).isoformat()
    export_audit_package(
        OUTPUT_DIR,
        sheets,
        full_articles,
        export_result,
        failures,
        client.request_log,
        started_at,
        finished_at,
        text_search_mode="api_results",
        request_log_scope="finalize_existing_outputs",
    )

    try:
        validate_outputs(EXCEL_PATH, sheets, export_result)
    except Exception as exc:  # noqa: BLE001 - finalizer may be intentionally chunked.
        _print_validation_summary(exc)
        return 1

    print("DEV outputs finalized successfully.")
    return 0


def _read_workbook(path: Path) -> dict[str, list[ArticleRecord]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheets: dict[str, list[ArticleRecord]] = {}
    url_to_id = _raw_url_to_id()
    for sheet_name in WORKSHEET_NAMES:
        worksheet = _worksheet_by_current_or_legacy_name(workbook, sheet_name)
        records: list[ArticleRecord] = []
        for platform, title, url in worksheet.iter_rows(min_row=2, max_col=3, values_only=True):
            if not platform and not title and not url:
                continue
            normalized_url = str(url or "").strip()
            article_id = url_to_id.get(normalized_url.rstrip("/"))
            records.append(
                ArticleRecord(
                    platform=str(platform or "DEV"),
                    title=str(title or ""),
                    url=normalized_url,
                    article_id=article_id,
                    source_article={},
                )
            )
        sheets[sheet_name] = records
    return sheets


def _worksheet_by_current_or_legacy_name(workbook, sheet_name: str):
    for lookup_name in worksheet_lookup_names(sheet_name):
        if lookup_name in workbook.sheetnames:
            return workbook[lookup_name]
    raise KeyError(f"Worksheet not found for {sheet_name!r}; available sheets: {workbook.sheetnames}")


def _dedupe_sheets(sheets: dict[str, list[ArticleRecord]]) -> dict[str, list[ArticleRecord]]:
    return {sheet_name: dedupe_records(sheets.get(sheet_name, [])) for sheet_name in WORKSHEET_NAMES}


def _print_validation_summary(exc: Exception) -> None:
    lines = str(exc).splitlines()
    print(f"Validation still has {len(lines)} issue(s).", file=sys.stderr)
    for line in lines[:25]:
        print(line, file=sys.stderr)
    if len(lines) > 25:
        print(f"... {len(lines) - 25} more issue(s) omitted.", file=sys.stderr)


def _recover_missing_raw_articles(
    client: ForemClient,
    sheets: dict[str, list[ArticleRecord]],
    full_articles: dict[int, dict],
    failures: list[ArticleFailure],
) -> None:
    url_to_id = _raw_url_to_id()
    missing_urls = sorted(
        {
            record.url.rstrip("/")
            for records in sheets.values()
            for record in records
            if record.url and record.url.rstrip("/") not in url_to_id
        }
    )
    if not missing_urls:
        LOGGER.info("No missing raw JSON articles.")
        return

    raw_dir = OUTPUT_DIR / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    LOGGER.info("Recovering %s missing raw JSON articles.", len(missing_urls))
    for url in missing_urls:
        path_parts = [part for part in urlsplit(url).path.split("/") if part]
        if len(path_parts) < 2:
            failures.append(ArticleFailure(None, url, "raw_recovery", "Could not parse DEV username/slug from URL."))
            continue
        username, slug = path_parts[0], path_parts[1]
        try:
            article = client.get_article_by_path(username, slug)
        except ForemAPIError as exc:
            failures.append(ArticleFailure(None, url, "raw_recovery", str(exc)))
            LOGGER.error("Could not recover raw article for url=%s: %s", url, exc)
            continue
        try:
            article_id = int(article["id"])
        except (KeyError, TypeError, ValueError):
            failures.append(ArticleFailure(None, url, "raw_recovery", "Recovered article has no numeric id."))
            continue
        raw_path = raw_dir / f"article_{article_id}.json"
        raw_path.write_text(json.dumps(article, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        full_articles[article_id] = article


def _existing_export_result(full_articles: dict[int, dict]) -> ArticleExportResult:
    result = ArticleExportResult()
    for article_id in sorted(full_articles):
        raw_path = OUTPUT_DIR / "raw" / f"article_{article_id}.json"
        if raw_path.exists():
            result.raw_paths[article_id] = raw_path
        pdf_path = _existing_pdf_path(article_id, full_articles[article_id])
        if pdf_path is not None:
            result.pdf_results[article_id] = PDFResult(article_id, pdf_path, True)
    return result


def _articles_missing_pdf(full_articles: dict[int, dict], export_result: ArticleExportResult) -> list[dict]:
    missing: list[dict] = []
    for article_id in sorted(full_articles):
        if article_id not in export_result.pdf_results:
            missing.append(full_articles[article_id])
    return missing


def _existing_pdf_path(article_id: int, article: dict) -> Path | None:
    exact = OUTPUT_DIR / "pdf" / f"DEV_{article_id}_{safe_slug(article)}.pdf"
    if exact.exists():
        return exact
    matches = sorted((OUTPUT_DIR / "pdf").glob(f"DEV_{article_id}_*.pdf"))
    return matches[0] if matches else None


def _raw_url_to_id() -> dict[str, int]:
    mapping: dict[str, int] = {}
    for raw_path in (OUTPUT_DIR / "raw").glob("article_*.json"):
        try:
            article = json.loads(raw_path.read_text(encoding="utf-8"))
            article_id = int(article["id"])
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        for key in ("url", "canonical_url"):
            value = str(article.get(key) or "").strip()
            if value:
                mapping[value.rstrip("/")] = article_id
    return mapping


def _raw_article_paths() -> dict[int, Path]:
    paths: dict[int, Path] = {}
    for raw_path in (OUTPUT_DIR / "raw").glob("article_*.json"):
        article_id_text = raw_path.stem.removeprefix("article_")
        if article_id_text.isdigit():
            paths[int(article_id_text)] = raw_path
    return paths


def _existing_pdf_ids() -> set[int]:
    ids: set[int] = set()
    for pdf_path in (OUTPUT_DIR / "pdf").glob("DEV_*.pdf"):
        parts = pdf_path.name.split("_", 2)
        if len(parts) >= 3 and parts[1].isdigit():
            ids.add(int(parts[1]))
    return ids


def _load_raw_articles_by_ids(raw_paths: dict[int, Path], article_ids: list[int]) -> list[dict]:
    articles: list[dict] = []
    for article_id in article_ids:
        try:
            articles.append(json.loads(raw_paths[article_id].read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, KeyError) as exc:
            LOGGER.error("Could not load raw article id=%s for PDF export: %s", article_id, exc)
    return articles


if __name__ == "__main__":
    raise SystemExit(main())
