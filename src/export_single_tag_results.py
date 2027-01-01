"""Export and compare single-tag DEV API results for tag-audit review."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .dev_api import ForemAPIError, ForemClient
from .retrieval import TAG_PER_PAGE

DELTA_START = date(2026, 7, 15)
DELTA_END = date(2026, 12, 31)

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "output_2026_12_delta"
AUDIT_DIR = OUTPUT_DIR / "audit"
SINGLE_TAG_DIR = OUTPUT_DIR / "single_tag"
DOWNLOADS = Path("C:/Users/Lenovo/Downloads")
TAG_FOLDER_REPORT = OUTPUT_DIR / "single_tag_tag_folder_comparison_2026-12-31.md"
TAG_FOLDER_COMPARISON_CSV = AUDIT_DIR / "single_tag_tag_folder_comparison.csv"
TAG_FOLDER_INTERSECTIONS_CSV = AUDIT_DIR / "single_tag_tag_folder_intersections.csv"
TAG_FOLDER_DIFFERENCES_CSV = AUDIT_DIR / "single_tag_tag_folder_url_differences.csv"


@dataclass(frozen=True)
class SingleTagTask:
    tag: str
    external_files: tuple[Path, ...]


SINGLE_TAG_TASKS: tuple[SingleTagTask, ...] = (
    SingleTagTask("team", (DOWNLOADS / "tag-team.csv", DOWNLOADS / "team-tag.csv")),
    SingleTagTask("ainative", (DOWNLOADS / "tag-ainative.csv", DOWNLOADS / "ainative_tag.csv")),
    SingleTagTask("ai-native", (DOWNLOADS / "tag-ai-native.csv", DOWNLOADS / "ai-native-tag.csv")),
    SingleTagTask("org", (DOWNLOADS / "tag-org.csv",)),
    SingleTagTask(
        "organizationalstructure",
        (DOWNLOADS / "tag-organizationalstructure.csv", DOWNLOADS / "organizational_structure-tag.csv"),
    ),
    SingleTagTask("organization", (DOWNLOADS / "tag-organization.csv", DOWNLOADS / "organization-tag.csv")),
    SingleTagTask("organizational", (DOWNLOADS / "tag-organizational.csv",)),
    SingleTagTask("organizations", (DOWNLOADS / "tag-organizations.csv",)),
    SingleTagTask("orgdesign", (DOWNLOADS / "tag-orgdesign.csv",)),
    SingleTagTask("structure", (DOWNLOADS / "structure-tag.csv",)),
)

TAG_FOLDER_FILES: tuple[tuple[str, Path], ...] = (
    ("ainative", DOWNLOADS / "tag-ainative.csv"),
    ("org", DOWNLOADS / "tag-org.csv"),
    ("organization", DOWNLOADS / "tag-organization.csv"),
    ("organizational", DOWNLOADS / "tag-organizational.csv"),
    ("organizationalstructure", DOWNLOADS / "tag-organizationalstructure.csv"),
    ("organizations", DOWNLOADS / "tag-organizations.csv"),
    ("orgdesign", DOWNLOADS / "tag-orgdesign.csv"),
    ("team", DOWNLOADS / "tag-team.csv"),
)


def main() -> int:
    SINGLE_TAG_DIR.mkdir(parents=True, exist_ok=True)
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    client = ForemClient()

    comparison_rows: list[dict[str, object]] = []
    our_sets: dict[str, set[str]] = {}
    our_counts: dict[str, int] = {}
    our_output_paths: dict[str, Path] = {}
    our_rows_by_tag: dict[str, dict[str, dict[str, object]]] = {}

    for task in SINGLE_TAG_TASKS:
        articles = fetch_tag_articles(client, task.tag)
        rows = [article_row(article) for article in articles]
        output_path = SINGLE_TAG_DIR / tag_output_filename(task.tag)
        write_article_csv(output_path, rows)
        our_urls = {normalise_url(row["URL"]) for row in rows if normalise_url(row["URL"])}
        our_sets[task.tag] = our_urls
        our_counts[task.tag] = len(our_urls)
        our_output_paths[task.tag] = output_path
        our_rows_by_tag[task.tag] = {normalise_url(row["URL"]): row for row in rows if normalise_url(row["URL"])}

        for external_file in task.external_files:
            external_rows = read_csv_rows(external_file) if external_file.exists() else []
            external_urls = extract_urls(external_rows)
            comparison_rows.append(
                {
                    "tag": task.tag,
                    "our_file": str(output_path),
                    "our_unique_urls": len(our_urls),
                    "external_file": external_file.name,
                    "external_exists": external_file.exists(),
                    "external_unique_urls": len(external_urls),
                    "overlap": len(our_urls & external_urls),
                    "external_not_in_our": len(external_urls - our_urls),
                    "our_not_in_external": len(our_urls - external_urls),
                }
            )

    intersection_rows = build_intersection_rows(our_sets)
    tag_folder_rows = build_tag_folder_comparison_rows(our_sets, our_output_paths)
    tag_folder_intersection_rows = build_tag_folder_intersection_rows(our_sets)
    tag_folder_difference_rows = build_tag_folder_difference_rows(our_rows_by_tag)
    write_csv(AUDIT_DIR / "single_tag_comparison.csv", comparison_rows)
    write_csv(AUDIT_DIR / "single_tag_intersections.csv", intersection_rows)
    write_csv(TAG_FOLDER_COMPARISON_CSV, tag_folder_rows)
    write_csv(TAG_FOLDER_INTERSECTIONS_CSV, tag_folder_intersection_rows)
    write_csv(TAG_FOLDER_DIFFERENCES_CSV, tag_folder_difference_rows)
    write_report(OUTPUT_DIR / "single_tag_comparison_2026-12-31.md", comparison_rows, intersection_rows, our_counts)
    write_tag_folder_report(TAG_FOLDER_REPORT, tag_folder_rows, tag_folder_intersection_rows)
    return 0


def fetch_tag_articles(
        client: ForemClient,
        tag: str,
        published_after: date = DELTA_START,
        published_before: date = DELTA_END,
) -> list[dict]:
    articles: list[dict] = []
    page = 1
    while True:
        try:
            page_articles = client.list_articles_by_tag(tag, page=page, per_page=TAG_PER_PAGE)
        except ForemAPIError as exc:
            raise RuntimeError(f"Failed to fetch tag={tag!r} page={page}: {exc}") from exc
        if not page_articles:
            break
        articles.extend(
            article
            for article in page_articles
            if in_date_range(article, published_after, published_before)
        )
        page += 1
    return articles


def article_row(article: dict) -> dict[str, object]:
    user = article.get("user") if isinstance(article.get("user"), dict) else {}
    return {
        "Platform": "DEV",
        "Title": article.get("title", ""),
        "URL": article.get("url") or article.get("canonical_url") or "",
        "Author": user.get("name") or user.get("username") or "",
        "Published": article.get("published_at") or article.get("published_timestamp") or "",
        "Description": article.get("description", ""),
        "Tags": article.get("tags") or ", ".join(article.get("tag_list") or []),
        "ReadingTime": article.get("reading_time_minutes", ""),
        "Reactions": article.get("public_reactions_count", ""),
        "Comments": article.get("comments_count", ""),
    }


def write_article_csv(path: Path, rows: list[dict[str, object]]) -> None:
    fieldnames = [
        "Platform",
        "Title",
        "URL",
        "Author",
        "Published",
        "Description",
        "Tags",
        "ReadingTime",
        "Reactions",
        "Comments",
    ]
    write_csv(path, rows, fieldnames)


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                return list(csv.DictReader(handle))
        except UnicodeDecodeError:
            continue
    with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
        return list(csv.DictReader(handle))


def extract_urls(rows: list[dict[str, str]]) -> set[str]:
    urls: set[str] = set()
    for row in rows:
        url = normalise_url(row.get("URL") or row.get("url") or "")
        if url:
            urls.add(url)
    return urls


def build_intersection_rows(our_sets: dict[str, set[str]]) -> list[dict[str, object]]:
    pairs = [
        ("ai-native", "organization", "01 tag AI-native organization"),
        ("ai-native", "team", "02 tag AI-native team"),
        ("ai-native", "organizationalstructure", "03 tag AI-native organizational structure"),
        ("ainative", "organization", "04 tag AInative organization"),
        ("ainative", "team", "05 tag AInative team"),
        ("ainative", "organizationalstructure", "06 tag AInative organizational structure"),
    ]
    return [
        {
            "left_tag": left,
            "right_tag": right,
            "corresponding_worksheet": sheet,
            "intersection_count": len(our_sets.get(left, set()) & our_sets.get(right, set())),
        }
        for left, right, sheet in pairs
    ]


def build_tag_folder_comparison_rows(
    our_sets: dict[str, set[str]],
    our_output_paths: dict[str, Path],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for tag, external_file in TAG_FOLDER_FILES:
        external_rows = read_csv_rows(external_file) if external_file.exists() else []
        external_urls = extract_urls(external_rows)
        our_urls = our_sets.get(tag, set())
        rows.append(
            {
                "tag": f"#{tag}",
                "meaning": f"DEV #{tag} tag results",
                "external_file": external_file.name,
                "external_exists": external_file.exists(),
                "external_unique_urls": len(external_urls),
                "our_file": str(our_output_paths.get(tag, "")),
                "our_unique_urls": len(our_urls),
                "overlap": len(external_urls & our_urls),
                "external_only": len(external_urls - our_urls),
                "our_only": len(our_urls - external_urls),
                "comparison_result": comparison_result(external_urls, our_urls),
            }
        )
    return rows


def build_tag_folder_intersection_rows(our_sets: dict[str, set[str]]) -> list[dict[str, object]]:
    external_sets = {
        tag: extract_urls(read_csv_rows(path)) if path.exists() else set()
        for tag, path in dict(TAG_FOLDER_FILES).items()
    }
    ai_native_path = DOWNLOADS / "ai-native-tag.csv"
    external_sets["ai-native"] = extract_urls(read_csv_rows(ai_native_path)) if ai_native_path.exists() else set()

    pairs = [
        ("ai-native", "organization", "01 tag AI-native organization", "ai-native-tag.csv", "tag-organization.csv"),
        ("ai-native", "team", "02 tag AI-native team", "ai-native-tag.csv", "tag-team.csv"),
        (
            "ai-native",
            "organizationalstructure",
            "03 tag AI-native organizational structure",
            "ai-native-tag.csv",
            "tag-organizationalstructure.csv",
        ),
        ("ainative", "organization", "04 tag AInative organization", "tag-ainative.csv", "tag-organization.csv"),
        ("ainative", "team", "05 tag AInative team", "tag-ainative.csv", "tag-team.csv"),
        (
            "ainative",
            "organizationalstructure",
            "06 tag AInative organizational structure",
            "tag-ainative.csv",
            "tag-organizationalstructure.csv",
        ),
    ]
    rows: list[dict[str, object]] = []
    for left, right, sheet, left_file, right_file in pairs:
        external_count = len(external_sets.get(left, set()) & external_sets.get(right, set()))
        our_count = len(our_sets.get(left, set()) & our_sets.get(right, set()))
        rows.append(
            {
                "corresponding_worksheet": sheet,
                "intersection": f"#{left} AND #{right}",
                "external_left_file": left_file,
                "external_right_file": right_file,
                "external_intersection_count": external_count,
                "our_intersection_count": our_count,
                "comparison_result": "both zero" if external_count == 0 and our_count == 0 else "needs review",
            }
        )
    return rows


def build_tag_folder_difference_rows(
    our_rows_by_tag: dict[str, dict[str, dict[str, object]]],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for tag, external_file in TAG_FOLDER_FILES:
        external_rows = read_csv_rows(external_file) if external_file.exists() else []
        external_by_url = {
            normalise_url(row.get("URL") or row.get("url") or ""): row
            for row in external_rows
            if normalise_url(row.get("URL") or row.get("url") or "")
        }
        our_by_url = our_rows_by_tag.get(tag, {})

        for url in sorted(set(external_by_url) - set(our_by_url)):
            row = external_by_url[url]
            rows.append(
                {
                    "tag": f"#{tag}",
                    "external_file": external_file.name,
                    "difference_type": "external_only",
                    "title": row.get("Title") or row.get("title") or "",
                    "url": url,
                    "published": row.get("Published") or row.get("published") or row.get("Published At") or "",
                    "tags": row.get("Tags") or row.get("tags") or "",
                }
            )

        for url in sorted(set(our_by_url) - set(external_by_url)):
            row = our_by_url[url]
            rows.append(
                {
                    "tag": f"#{tag}",
                    "external_file": external_file.name,
                    "difference_type": "our_only",
                    "title": row.get("Title") or "",
                    "url": url,
                    "published": row.get("Published") or "",
                    "tags": row.get("Tags") or "",
                }
            )
    return rows


def comparison_result(external_urls: set[str], our_urls: set[str]) -> str:
    if external_urls == our_urls:
        return "exact match"
    if external_urls <= our_urls:
        return "external is subset of ours"
    if our_urls <= external_urls:
        return "ours is subset of external"
    return "partial overlap"


def write_csv(path: Path, rows: list[dict[str, object]], fieldnames: list[str] | None = None) -> None:
    if fieldnames is None:
        fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_report(
    path: Path,
    comparison_rows: list[dict[str, object]],
    intersection_rows: list[dict[str, object]],
    our_counts: dict[str, int],
) -> None:
    lines = [
        "# DEV Single-Tag Comparison",
        "",
        "This report exports our own official DEV API single-tag results and compares them with external single-tag CSV files.",
        "",
        "## Our Single-Tag API Results",
        "",
        "| Tag | Our unique URLs | Our CSV |",
        "| --- | ---: | --- |",
    ]
    for task in SINGLE_TAG_TASKS:
        output_path = SINGLE_TAG_DIR / tag_output_filename(task.tag)
        lines.append(f"| `#{task.tag}` | {our_counts.get(task.tag, 0)} | `{output_path}` |")

    lines.extend(
        [
            "",
            "## External File Comparison",
            "",
            "| Tag | External file | External URLs | Our URLs | Overlap | External-only | Our-only |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in comparison_rows:
        lines.append(
            f"| `#{row['tag']}` | `{row['external_file']}` | {row['external_unique_urls']} | "
            f"{row['our_unique_urls']} | {row['overlap']} | {row['external_not_in_our']} | "
            f"{row['our_not_in_external']} |"
        )

    lines.extend(
        [
            "",
            "## Tag Intersections From Our Single-Tag Results",
            "",
            "| Corresponding worksheet | Intersection | Rows |",
            "| --- | --- | ---: |",
        ]
    )
    for row in intersection_rows:
        lines.append(
            f"| `{row['corresponding_worksheet']}` | `#{row['left_tag']} AND #{row['right_tag']}` | "
            f"{row['intersection_count']} |"
        )

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_tag_folder_report(
    path: Path,
    comparison_rows: list[dict[str, object]],
    intersection_rows: list[dict[str, object]],
) -> None:
    lines = [
        "# DEV Tag-Folder Single-Tag Comparison",
        "",
        "This report focuses on the external `tag-*.csv` single-tag folder and compares each file with our official DEV API single-tag export.",
        "",
        "## Single-Tag File Comparison",
        "",
        "| External file | Meaning | External URLs | Our URLs | Overlap | External-only | Our-only | Result |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in comparison_rows:
        lines.append(
            f"| `{row['external_file']}` | `{row['meaning']}` | {row['external_unique_urls']} | "
            f"{row['our_unique_urls']} | {row['overlap']} | {row['external_only']} | "
            f"{row['our_only']} | {row['comparison_result']} |"
        )

    lines.extend(
        [
            "",
            "## Research Tag Intersections",
            "",
            "These rows show why the formal tag-intersection worksheets are empty.",
            "",
            "| Corresponding worksheet | Intersection | External intersection | Our intersection | Result |",
            "| --- | --- | ---: | ---: | --- |",
        ]
    )
    for row in intersection_rows:
        lines.append(
            f"| `{row['corresponding_worksheet']}` | `{row['intersection']}` | "
            f"{row['external_intersection_count']} | {row['our_intersection_count']} | "
            f"{row['comparison_result']} |"
        )

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def normalise_url(value: object) -> str:
    url = str(value or "").strip()
    if not url:
        return ""
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def tag_output_filename(tag: str) -> str:
    if tag == "organizationalstructure":
        return "DEV_tag_organizational_structure.csv"
    return f"DEV_tag_{tag}.csv"


if __name__ == "__main__":
    raise SystemExit(main())
