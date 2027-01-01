"""Prepare normalized all-record and deduplicated screening datasets."""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from openpyxl import load_workbook
from .retrieval import in_date_range

DELTA_START = date(2026, 7, 15)
DELTA_END = date(2026, 12, 31)

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "output_2026_12_delta"
FINAL_DIR = OUTPUT_DIR / "final_selection"
DOWNLOADS = Path("C:/Users/Lenovo/Downloads")

DEV_WORKBOOK = OUTPUT_DIR / "DEV_retrieval_2026-07-15_to_2026-12-31.xlsx"
SINGLE_TAG_DIR = OUTPUT_DIR / "single_tag"
MANIFEST_CSV = OUTPUT_DIR / "audit" / "article_manifest.csv"

PAYLOAD_JSON = FINAL_DIR / "final_selection_dataset_payload.json"
ALL_RECORDS_CSV = FINAL_DIR / "all_records_before_dedup.csv"
DEDUPED_CSV = FINAL_DIR / "deduped_screening_records.csv"
SOURCE_COUNTS_CSV = FINAL_DIR / "source_counts.csv"


DEV_TAG_SOURCES = [
    ("DEV", "DEV tag", "#ai-native", SINGLE_TAG_DIR / "DEV_tag_ai-native.csv"),
    ("DEV", "DEV tag", "#ainative", SINGLE_TAG_DIR / "DEV_tag_ainative.csv"),
    ("DEV", "DEV tag", "#organization", SINGLE_TAG_DIR / "DEV_tag_organization.csv"),
    ("DEV", "DEV tag", "#team", SINGLE_TAG_DIR / "DEV_tag_team.csv"),
    (
        "DEV",
        "DEV tag",
        "#organizationalstructure",
        SINGLE_TAG_DIR / "DEV_tag_organizational_structure.csv",
    ),
]

DEV_KEYWORD_SHEETS = [
    ("DEV", "DEV API Search", "AI-native organization", "07 API AI-native organization"),
    ("DEV", "DEV API Search", "AI-native team", "08 API AI-native team"),
    (
        "DEV",
        "DEV API Search",
        "AI-native Organizational Structure",
        "09 API AI-native org structure",
    ),
    ("DEV", "DEV API Search", "AI native organization", "10 API AI native organization"),
    ("DEV", "DEV API Search", "AI native team", "11 API AI native team"),
    (
        "DEV",
        "DEV API Search",
        "AI native Organizational Structure",
        "12 API AI native org structure",
    ),
]

MEDIUM_EXPECTED_QUERIES = [
    "AI-native Organization",
    "AI-native team",
    "AI-native Organizational Structure",
    "AI native organization",
    "AI native team",
    "AI native Organizational Structure",
]

MEDIUM_FILES = [
    DOWNLOADS / "AI-native team.xlsx",
    DOWNLOADS / "“AI native organization”.xlsx",
    DOWNLOADS / "“AI native team”.xlsx",
]

ALL_HEADERS = [
    "No.",
    "Platform",
    "Source Type",
    "Search String",
    "Title",
    "URL",
    "Normalized URL",
    "Original File",
    "Original Sheet",
    "Source Row",
    "Notes",
]

DEDUPED_HEADERS = [
    "No.",
    "Platform",
    "Title",
    "URL",
    "Normalized URL",
    "Source Count",
    "Source Types",
    "Search Strings / Tags",
    "All Source Rows",
    "Original Notes",
    "人工筛选结果",
    "排除原因",
    "备注",
]

SOURCE_COUNT_HEADERS = [
    "Platform",
    "Source Type",
    "Search String",
    "Records Before Dedup",
    "Unique URLs",
    "Source File",
    "Notes",
]


def main() -> int:
    FINAL_DIR.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, object]] = []
    source_notes: dict[tuple[str, str, str], dict[str, object]] = {}

    read_dev_tag_records(records, source_notes)
    read_dev_keyword_records(records, source_notes)
    read_medium_records(records, source_notes)

    for index, record in enumerate(records, start=1):
        record["No."] = index

    deduped = dedupe_records(records)
    source_counts = build_source_counts(records, source_notes)
    notes = build_notes(records, deduped)

    write_csv(ALL_RECORDS_CSV, records, ALL_HEADERS)
    write_csv(DEDUPED_CSV, deduped, DEDUPED_HEADERS)
    write_csv(SOURCE_COUNTS_CSV, source_counts, SOURCE_COUNT_HEADERS)
    PAYLOAD_JSON.write_text(
        json.dumps(
            {
                "all_records": records,
                "deduped_records": deduped,
                "source_counts": source_counts,
                "notes": notes,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(json.dumps(notes, ensure_ascii=False, indent=2))
    return 0


def read_dev_tag_records(records: list[dict[str, object]], source_notes: dict[tuple[str, str, str], dict[str, object]]):
    for platform, source_type, search_string, path in DEV_TAG_SOURCES:
        source_key = (platform, source_type, search_string)
        rows = read_csv_rows(path) if path.exists() else []
        source_notes[source_key] = {
            "source_file": str(path),
            "notes": "DEV official API single-tag export",
            "expected_zero": False,
        }
        for row_index, row in enumerate(rows, start=2):
            url = row.get("URL") or row.get("url") or ""
            if not normalise_url(url):
                continue
            pub = row.get("Published") or row.get("published_at") or ""
            if not in_date_range({"published_at": pub}, DELTA_START, DELTA_END):
                continue
            records.append(
                make_record(
                    platform,
                    source_type,
                    search_string,
                    row.get("Title") or row.get("title") or "",
                    url,
                    path,
                    "",
                    row_index,
                    row.get("Notes") or "",
                )
            )

def load_manifest_dates(manifest_csv: Path) -> dict[str, str]:
    mapping: dict[str, str] = {}
    if not manifest_csv.exists():
        return mapping
    for row in read_csv_rows(manifest_csv):
        pub = row.get("published_at") or ""
        for key in ("dev_url", "canonical_url"):
            norm = normalise_url(row.get(key) or "")
            if norm and pub:
                mapping[norm] = pub
    return mapping

def read_dev_keyword_records(
    records: list[dict[str, object]],
    source_notes: dict[tuple[str, str, str], dict[str, object]],
):
    if not DEV_WORKBOOK.exists():
        return
    url_dates = load_manifest_dates(MANIFEST_CSV)
    workbook = load_workbook(DEV_WORKBOOK, read_only=True, data_only=True)
    for platform, source_type, search_string, sheet_name in DEV_KEYWORD_SHEETS:
        source_key = (platform, source_type, search_string)
        worksheet = workbook[sheet_name]
        source_notes[source_key] = {
            "source_file": str(DEV_WORKBOOK),
            "notes": f"Worksheet: {sheet_name}",
            "expected_zero": False,
        }
        for row_index, row in enumerate(worksheet.iter_rows(min_row=2, max_col=3, values_only=True), start=2):
            platform_value, title, url = row
            norm_url = normalise_url(url)
            if not normalise_url(url):
                continue
            pub = url_dates.get(norm_url, "")
            if not in_date_range({"published_at": pub}, DELTA_START, DELTA_END):
                continue
            records.append(
                make_record(
                    str(platform_value or platform),
                    source_type,
                    search_string,
                    str(title or ""),
                    str(url or ""),
                    DEV_WORKBOOK,
                    sheet_name,
                    row_index,
                    "",
                )
            )


def read_medium_records(
    records: list[dict[str, object]],
    source_notes: dict[tuple[str, str, str], dict[str, object]],
):
    seen_queries: set[str] = set()
    for path in MEDIUM_FILES:
        if not path.exists():
            continue
        workbook = load_workbook(path, read_only=True, data_only=True)
        for worksheet in workbook.worksheets:
            if worksheet.max_row < 2:
                continue
            header = [str(cell.value or "").strip().lower() for cell in next(worksheet.iter_rows(min_row=1, max_row=1))]
            if "url" not in header and "平台" not in header and worksheet.max_column < 2:
                continue
            rows = list(worksheet.iter_rows(min_row=2, values_only=True))
            if is_medium_combined_sheet(header):
                read_medium_combined_rows(records, source_notes, path, worksheet.title, rows, seen_queries)
            else:
                query = query_from_medium_file(path)
                source_key = ("Medium", "Medium quoted keyword", query)
                source_notes[source_key] = {
                    "source_file": str(path),
                    "notes": f"Worksheet: {worksheet.title}",
                    "expected_zero": False,
                }
                seen_queries.add(query)
                for row_index, row in enumerate(rows, start=2):
                    title = str(row[0] or "") if len(row) > 0 else ""
                    url = str(row[1] or "") if len(row) > 1 else ""
                    notes = str(row[2] or "") if len(row) > 2 else ""
                    if not normalise_url(url):
                        continue
                    records.append(make_record("Medium", "Medium quoted keyword", query, title, url, path, worksheet.title, row_index, notes))

    for query in MEDIUM_EXPECTED_QUERIES:
        source_key = ("Medium", "Medium quoted keyword", query)
        source_notes.setdefault(
            source_key,
            {
                "source_file": "",
                "notes": "No source rows supplied; treated as 0 results in this consolidation.",
                "expected_zero": True,
            },
        )


def read_medium_combined_rows(
    records: list[dict[str, object]],
    source_notes: dict[tuple[str, str, str], dict[str, object]],
    path: Path,
    sheet_name: str,
    rows: list[tuple],
    seen_queries: set[str],
):
    current_query = ""
    for row_index, row in enumerate(rows, start=2):
        keyword = str(row[1] or "").strip() if len(row) > 1 else ""
        if keyword:
            current_query = clean_medium_keyword(keyword)
            source_key = ("Medium", "Medium quoted keyword", current_query)
            source_notes[source_key] = {
                "source_file": str(path),
                "notes": f"Worksheet: {sheet_name}",
                "expected_zero": "(0)" in keyword,
            }
            seen_queries.add(current_query)
        url = str(row[2] or "").strip() if len(row) > 2 else ""
        title = str(row[3] or "").strip() if len(row) > 3 else ""
        notes = str(row[4] or "").strip() if len(row) > 4 else ""
        if not current_query or not normalise_url(url):
            continue
        records.append(make_record("Medium", "Medium quoted keyword", current_query, title, url, path, sheet_name, row_index, notes))


def make_record(
    platform: str,
    source_type: str,
    search_string: str,
    title: str,
    url: str,
    original_file: Path,
    original_sheet: str,
    source_row: int,
    notes: str,
) -> dict[str, object]:
    return {
        "No.": "",
        "Platform": platform_platform(platform),
        "Source Type": source_type,
        "Search String": search_string,
        "Title": clean_text(title),
        "URL": clean_text(url),
        "Normalized URL": normalise_url(url),
        "Original File": str(original_file),
        "Original Sheet": original_sheet,
        "Source Row": source_row,
        "Notes": clean_text(notes),
    }


def dedupe_records(records: list[dict[str, object]]) -> list[dict[str, object]]:
    groups: dict[str, list[dict[str, object]]] = defaultdict(list)
    for record in records:
        key = str(record["Normalized URL"])
        if key:
            groups[key].append(record)

    deduped = []
    for index, (url_key, group) in enumerate(groups.items(), start=1):
        title = first_nonempty(group, "Title")
        url = first_nonempty(group, "URL")
        platforms = sorted({str(row["Platform"]) for row in group if row.get("Platform")})
        source_types = sorted({str(row["Source Type"]) for row in group if row.get("Source Type")})
        search_strings = unique_in_order(str(row["Search String"]) for row in group if row.get("Search String"))
        source_rows = [
            f"{Path(str(row['Original File'])).name}"
            + (f"::{row['Original Sheet']}" if row.get("Original Sheet") else "")
            + f"::row {row['Source Row']}"
            for row in group
        ]
        notes = unique_in_order(str(row["Notes"]) for row in group if row.get("Notes") and str(row["Notes"]) != "0")
        deduped.append(
            {
                "No.": index,
                "Platform": "; ".join(platforms),
                "Title": title,
                "URL": url,
                "Normalized URL": url_key,
                "Source Count": len(group),
                "Source Types": "; ".join(source_types),
                "Search Strings / Tags": "; ".join(search_strings),
                "All Source Rows": "; ".join(source_rows),
                "Original Notes": "; ".join(notes),
                "人工筛选结果": "",
                "排除原因": "",
                "备注": "",
            }
        )
    deduped.sort(key=lambda row: (str(row["Platform"]), int(row["No."])))
    for index, row in enumerate(deduped, start=1):
        row["No."] = index
    return deduped


def build_source_counts(records: list[dict[str, object]], source_notes: dict[tuple[str, str, str], dict[str, object]]) -> list[dict[str, object]]:
    rows = []
    for platform, source_type, search_string in sorted(source_notes):
        group = [
            record
            for record in records
            if record["Platform"] == platform and record["Source Type"] == source_type and record["Search String"] == search_string
        ]
        metadata = source_notes[(platform, source_type, search_string)]
        rows.append(
            {
                "Platform": platform,
                "Source Type": source_type,
                "Search String": search_string,
                "Records Before Dedup": len(group),
                "Unique URLs": len({record["Normalized URL"] for record in group if record["Normalized URL"]}),
                "Source File": metadata.get("source_file", ""),
                "Notes": metadata.get("notes", ""),
            }
        )
    return rows


def build_notes(records: list[dict[str, object]], deduped: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        {"Metric": "All records before dedup", "Value": len(records)},
        {"Metric": "Unique records after URL dedup", "Value": len(deduped)},
        {"Metric": "Deduplication key", "Value": "Normalized URL: lowercase scheme/host, trimmed trailing slash, removed query and fragment"},
        {"Metric": "DEV scope", "Value": "5 core single-tag exports plus 6 official API Search worksheets"},
        {"Metric": "Medium scope", "Value": "Quoted keyword results parsed from supplied workbooks; missing AI native Organizational Structure treated as 0 supplied rows"},
        {"Metric": "Manual screening columns", "Value": "人工筛选结果 / 排除原因 / 备注 are intentionally blank for human coding"},
    ]


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                return list(csv.DictReader(handle))
        except UnicodeDecodeError:
            continue
    with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, object]], headers: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def is_medium_combined_sheet(header: list[str]) -> bool:
    return "keyword" in header and "platform" in header and "url" in header


def query_from_medium_file(path: Path) -> str:
    name = path.stem.strip("“”\"")
    return name


def clean_medium_keyword(value: str) -> str:
    cleaned = re.sub(r"\(\d+\)\s*$", "", value.strip()).strip()
    return cleaned.strip("\"“”")


def platform_platform(value: str) -> str:
    lowered = str(value or "").strip().lower()
    if lowered == "medium":
        return "Medium"
    if lowered == "dev":
        return "DEV"
    return str(value or "").strip() or "Unknown"


def clean_text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def normalise_url(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, "", ""))


def first_nonempty(rows: list[dict[str, object]], key: str) -> str:
    for row in rows:
        value = clean_text(row.get(key, ""))
        if value:
            return value
    return ""


def unique_in_order(values) -> list[str]:
    seen = set()
    output = []
    for value in values:
        value = clean_text(value)
        if value and value not in seen:
            output.append(value)
            seen.add(value)
    return output


if __name__ == "__main__":
    raise SystemExit(main())
