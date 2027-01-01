"""Audit exports for a reproducible grey-literature collection package."""

from __future__ import annotations

import csv
import hashlib
import json
import platform
import sys
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

from .article_export import ArticleExportResult
from .dev_api import APIRequestRecord
from .excel_export import HEADERS
from .retrieval import ArticleFailure, ArticleRecord, TASKS, WORKSHEET_NAMES, tags_text, worksheet_display_name

AUDIT_DIRNAME = "audit"
SHANGHAI_TZ = timezone(timedelta(hours=8), "Asia/Shanghai")


def export_audit_package(
    output_dir: Path,
    sheets: dict[str, list[ArticleRecord]],
    full_articles: dict[int, dict[str, Any]],
    export_result: ArticleExportResult,
    failures: list[ArticleFailure],
    request_log: list[APIRequestRecord] | None,
    started_at: str,
    finished_at: str,
    text_search_mode: str,
    request_log_scope: str = "full_collection_run",
) -> dict[str, Path]:
    audit_dir = output_dir / AUDIT_DIRNAME
    audit_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "api_requests": audit_dir / "api_requests.csv",
        "query_results": audit_dir / "query_results.csv",
        "article_manifest": audit_dir / "article_manifest.csv",
        "run_manifest": audit_dir / "run_manifest.json",
        "collection_protocol": output_dir / "collection_protocol_2026-07-15_to_2026-12-31.md",
    }

    write_api_requests(paths["api_requests"], request_log or [])
    write_query_results(paths["query_results"], request_log or [], sheets)
    write_article_manifest(paths["article_manifest"], sheets, full_articles, export_result)
    write_run_manifest(
        paths["run_manifest"],
        output_dir,
        sheets,
        full_articles,
        export_result,
        failures,
        request_log or [],
        started_at,
        finished_at,
        text_search_mode,
        request_log_scope,
    )
    write_collection_protocol(paths["collection_protocol"])
    return paths


def write_api_requests(path: Path, request_log: list[APIRequestRecord]) -> None:
    fieldnames = [
        "requested_at",
        "method",
        "url",
        "path",
        "params",
        "status_code",
        "attempt",
        "elapsed_ms",
        "result_type",
        "item_count",
        "retryable",
        "error",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for record in request_log:
            writer.writerow(record.to_row())


def write_query_results(
    path: Path,
    request_log: list[APIRequestRecord],
    sheets: dict[str, list[ArticleRecord]],
) -> None:
    rows: list[dict[str, Any]] = []
    for record in request_log:
        if record.path not in {"/api/articles", "/api/articles/search"}:
            continue
        params = record.params or {}
        rows.append(
            {
                "requested_at": record.requested_at,
                "endpoint": record.path,
                "retrieval_type": "tag" if record.path == "/api/articles" else "text",
                "tag": params.get("tag", ""),
                "query": params.get("q", ""),
                "page": params.get("page", ""),
                "per_page": params.get("per_page", ""),
                "status_code": record.status_code,
                "result_count": record.item_count,
                "empty_page": record.item_count == 0,
                "attempt": record.attempt,
                "elapsed_ms": record.elapsed_ms,
            }
        )

    if not rows:
        rows.extend(_fallback_query_summary_from_sheets(sheets))

    fieldnames = [
        "requested_at",
        "endpoint",
        "retrieval_type",
        "tag",
        "query",
        "page",
        "per_page",
        "status_code",
        "result_count",
        "empty_page",
        "attempt",
        "elapsed_ms",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_article_manifest(
    path: Path,
    sheets: dict[str, list[ArticleRecord]],
    full_articles: dict[int, dict[str, Any]],
    export_result: ArticleExportResult,
) -> None:
    membership = _article_membership(sheets)
    fieldnames = [
        "article_id",
        "title",
        "dev_url",
        "canonical_url",
        "included_sheets",
        "published_at",
        "tags",
        "body_markdown_chars",
        "body_html_chars",
        "raw_json_path",
        "raw_json_sha256",
        "pdf_path",
        "pdf_sha256",
        "pdf_success",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for article_id in sorted(full_articles):
            article = full_articles[article_id]
            raw_path = export_result.raw_paths.get(article_id)
            pdf_result = export_result.pdf_results.get(article_id)
            pdf_path = pdf_result.path if pdf_result and pdf_result.path else None
            writer.writerow(
                {
                    "article_id": article_id,
                    "title": article.get("title", ""),
                    "dev_url": article.get("url", ""),
                    "canonical_url": article.get("canonical_url", ""),
                    "included_sheets": ";".join(membership.get(article_id, [])),
                    "published_at": article.get("published_at")
                    or article.get("published_timestamp")
                    or article.get("readable_publish_date")
                    or "",
                    "tags": tags_text(article),
                    "body_markdown_chars": len(str(article.get("body_markdown") or "")),
                    "body_html_chars": len(str(article.get("body_html") or "")),
                    "raw_json_path": str(raw_path or ""),
                    "raw_json_sha256": sha256_file(raw_path) if raw_path and raw_path.exists() else "",
                    "pdf_path": str(pdf_path or ""),
                    "pdf_sha256": sha256_file(pdf_path) if pdf_path and pdf_path.exists() else "",
                    "pdf_success": bool(pdf_result and pdf_result.success),
                }
            )


def write_run_manifest(
    path: Path,
    output_dir: Path,
    sheets: dict[str, list[ArticleRecord]],
    full_articles: dict[int, dict[str, Any]],
    export_result: ArticleExportResult,
    failures: list[ArticleFailure],
    request_log: list[APIRequestRecord],
    started_at: str,
    finished_at: str,
    text_search_mode: str,
    request_log_scope: str,
) -> None:
    manifest = {
        "study": "AI-native organization grey literature retrieval",
        "platform": "DEV Community",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "started_at_utc": started_at,
        "finished_at_utc": finished_at,
        "collection_window": {
            "planned_start": "2026-07-15",
            "planned_end": "2026-12-31",
            "current_run_date": datetime.now(SHANGHAI_TZ).date().isoformat(),
            "timezone": "Asia/Shanghai",
        },
        "python": {
            "version": sys.version,
            "executable": sys.executable,
            "platform": platform.platform(),
        },
        "dependencies": _dependency_versions(),
        "forem_api": {
            "base_url": "https://dev.to",
            "accept_header": "application/vnd.forem.api-v1+json",
            "tag_endpoint": "/api/articles?tag={tag}&page={page}&per_page={per_page}",
            "search_endpoint": "/api/articles/search?q={query}&page={page}&per_page={per_page}",
            "article_endpoint": "/api/articles/{article_id}",
            "text_search_mode": text_search_mode,
            "request_log_scope": request_log_scope,
        },
        "tasks": [asdict(task) for task in TASKS],
        "worksheet_names": list(WORKSHEET_NAMES),
        "excel_columns": list(HEADERS),
        "sheet_counts": {name: len(sheets.get(name, [])) for name in WORKSHEET_NAMES},
        "unique_article_count": len(full_articles),
        "raw_json_count": len(export_result.raw_paths),
        "pdf_success_count": export_result.pdf_success_count,
        "api_request_count": len(request_log),
        "failures": [asdict(failure) for failure in failures],
        "outputs": {
            "root": str(output_dir),
            "excel": str(output_dir / "DEV_retrieval_2026-07-15_to_2026-12-31.xlsx"),
            "raw_dir": str(output_dir / "raw"),
            "pdf_dir": str(output_dir / "pdf"),
            "audit_dir": str(output_dir / AUDIT_DIRNAME),
        },
    }
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_collection_protocol(path: Path) -> None:
    worksheet_list = "\n".join(
        f"{index}. `{sheet_name}` - {worksheet_display_name(sheet_name)}"
        for index, sheet_name in enumerate(WORKSHEET_NAMES, start=1)
    )
    text = """# Collection Protocol: DEV Community Grey Literature Retrieval

Version: 2026-07-15_to_2026-12-31

## Objective

Collect DEV Community grey literature related to AI-native organizations using the official Forem API. The retrieval stage is designed to be reproducible and auditable; relevance screening and qualitative coding are separate downstream stages.

## Platform

- Platform: DEV Community
- Base URL: https://dev.to
- API family: Forem API v1
- Official documentation: https://developers.forem.com/api/v1

All API requests include:

```text
Accept: application/vnd.forem.api-v1+json
```

If `DEV_API_KEY` is present, requests also include `api-key`.

## Retrieval Tasks

The workbook contains exactly 12 DEV worksheets:

{worksheet_list}

Each worksheet contains only:

```text
Platform, Title, URL
```

## Tag Retrieval

Endpoint:

```text
GET /api/articles?tag={tag}&page={page}&per_page={per_page}
```

Tags are lowercase. Tag retrieval paginates until an empty page is returned. Tag intersections are computed locally by article ID; the API `tags=a,b` parameter is not used because it behaves as OR, not AND.

## Content Retrieval

Endpoint:

```text
GET /api/articles/search?q={query}&page={page}&per_page=30
```

Queries:

- `AI-native organization`
- `AI-native team`
- `AI-native Organizational Structure`
- `AI native organization`
- `AI native team`
- `AI native Organizational Structure`

For each query, search retrieval paginates until an empty page is returned. Forem documentation describes `/api/articles/search` as keyword search with lexical matching over terms, tags, and titles/body. It is not treated as an exact phrase search in this collection. Every API-ranked candidate returned before the first empty page is retained, then full article content is retrieved through the single-article endpoint.

## Full Article Retrieval

Endpoint:

```text
GET /api/articles/{article_id}
```

For every unique article retained in the 12 worksheets, the complete single-article API object is saved under `output/raw/`, and a PDF rendering of the article content and structure is saved under `output/pdf/`.

## Deduplication

- Within each worksheet: deduplicate by article ID, or normalized URL when ID is missing.
- Across worksheets: keep duplicates in the workbook so each retrieval task remains auditable.
- For raw JSON and PDF: globally deduplicate by article ID.

## Audit Outputs

The collector writes:

- `output_2026_12_delta/audit/api_requests.csv`
- `output_2026_12_delta/audit/query_results.csv`
- `output_2026_12_delta/audit/article_manifest.csv`
- `output_2026_12_delta/audit/run_manifest.json`
- `output_2026_12_delta/collection_protocol_2026-07-15_to_2026-12-31.md`

These files record API calls, page counts, article membership across retrieval tasks, hashes of raw JSON/PDF files, failure records, and runtime metadata.
"""
    text = text.replace("{worksheet_list}", worksheet_list)
    path.write_text(text, encoding="utf-8")


def build_existing_export_result(output_dir: Path) -> ArticleExportResult:
    from .article_export import ArticleExportResult
    from .pdf_export import PDFResult

    result = ArticleExportResult()
    for raw_path in (output_dir / "raw").glob("article_*.json"):
        article_id_text = raw_path.stem.removeprefix("article_")
        if article_id_text.isdigit():
            result.raw_paths[int(article_id_text)] = raw_path
    for pdf_path in (output_dir / "pdf").glob("DEV_*.pdf"):
        parts = pdf_path.name.split("_", 2)
        if len(parts) >= 3 and parts[1].isdigit():
            article_id = int(parts[1])
            result.pdf_results[article_id] = PDFResult(article_id, pdf_path, True)
    return result


def load_full_articles_from_raw(output_dir: Path) -> dict[int, dict[str, Any]]:
    articles: dict[int, dict[str, Any]] = {}
    for raw_path in (output_dir / "raw").glob("article_*.json"):
        try:
            article = json.loads(raw_path.read_text(encoding="utf-8"))
            article_id = int(article["id"])
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        articles[article_id] = article
    return articles


def sha256_file(path: Path | None) -> str:
    if path is None:
        return ""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _article_membership(sheets: dict[str, list[ArticleRecord]]) -> dict[int, list[str]]:
    membership: dict[int, list[str]] = {}
    for sheet_name in WORKSHEET_NAMES:
        for record in sheets.get(sheet_name, []):
            if record.article_id is not None:
                membership.setdefault(record.article_id, []).append(sheet_name)
    return membership


def _fallback_query_summary_from_sheets(sheets: dict[str, list[ArticleRecord]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    generated = datetime.now(timezone.utc).isoformat()
    for task in TASKS:
        rows.append(
            {
                "requested_at": generated,
                "endpoint": "/api/articles/search" if task.kind == "text" else "/api/articles",
                "retrieval_type": "text" if task.kind == "text" else "tag_intersection",
                "tag": " AND ".join(task.tags or ()),
                "query": task.query or "",
                "page": "",
                "per_page": "",
                "status_code": "",
                "result_count": len(sheets.get(task.sheet_name, [])),
                "empty_page": len(sheets.get(task.sheet_name, [])) == 0,
                "attempt": "",
                "elapsed_ms": "",
            }
        )
    return rows


def _dependency_versions() -> dict[str, str]:
    packages = ["beautifulsoup4", "markdown", "openpyxl", "playwright", "requests", "weasyprint"]
    versions: dict[str, str] = {}
    for package in packages:
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = "not installed"
    return versions
