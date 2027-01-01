"""Retrieval task definitions and DEV article collection logic."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Literal
from datetime import date, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from .dev_api import ForemAPIError, ForemClient

LOGGER = logging.getLogger(__name__)

TaskKind = Literal["tag_intersection", "text"]
TextSearchMode = Literal["api_results", "verified_exact"]
TAG_PER_PAGE = 100
SEARCH_PER_PAGE = 30
SEARCH_FALLBACK_PER_PAGE = 30

# 正式采集：不设置分页数量上限，直到 API 返回没有更多结果
MAX_TAG_PAGES = None
MAX_SEARCH_PAGES = None

@dataclass(frozen=True)
class RetrievalTask:
    sheet_name: str
    kind: TaskKind
    tags: tuple[str, str] | None = None
    query: str | None = None
    exact_match: str | None = None


@dataclass
class ArticleRecord:
    platform: str
    title: str
    url: str
    article_id: int | None
    source_article: dict[str, Any] = field(repr=False)


@dataclass
class ArticleFailure:
    article_id: int | None
    url: str | None
    stage: str
    reason: str


@dataclass
class RetrievalResult:
    sheets: dict[str, list[ArticleRecord]]
    full_articles: dict[int, dict[str, Any]]
    failures: list[ArticleFailure]


TASKS: tuple[RetrievalTask, ...] = (
    RetrievalTask(
        "01 tag AI-native organization",
        "tag_intersection",
        tags=("ai-native", "organization"),
    ),
    RetrievalTask(
        "02 tag AI-native team",
        "tag_intersection",
        tags=("ai-native", "team"),
    ),
    RetrievalTask(
        "03 tag AI-native org structure",
        "tag_intersection",
        tags=("ai-native", "organizationalstructure"),
    ),
    RetrievalTask(
        "04 tag AInative organization",
        "tag_intersection",
        tags=("ainative", "organization"),
    ),
    RetrievalTask(
        "05 tag AInative team",
        "tag_intersection",
        tags=("ainative", "team"),
    ),
    RetrievalTask(
        "06 tag AInative org structure",
        "tag_intersection",
        tags=("ainative", "organizationalstructure"),
    ),
    RetrievalTask(
        "07 API AI-native organization",
        "text",
        query="AI-native organization",
        exact_match="AI-native organization",
    ),
    RetrievalTask(
        "08 API AI-native team",
        "text",
        query="AI-native team",
        exact_match="AI-native team",
    ),
    RetrievalTask(
        "09 API AI-native org structure",
        "text",
        query="AI-native Organizational Structure",
        exact_match="AI-native Organizational Structure",
    ),
    RetrievalTask(
        "10 API AI native organization",
        "text",
        query="AI native organization",
        exact_match="AI native organization",
    ),
    RetrievalTask(
        "11 API AI native team",
        "text",
        query="AI native team",
        exact_match="AI native team",
    ),
    RetrievalTask(
        "12 API AI native org structure",
        "text",
        query="AI native Organizational Structure",
        exact_match="AI native Organizational Structure",
    ),
)

WORKSHEET_NAMES: tuple[str, ...] = tuple(task.sheet_name for task in TASKS)

WORKSHEET_DISPLAY_NAMES: dict[str, str] = {
    "01 tag AI-native organization": "01 tag AI-native AND organization",
    "02 tag AI-native team": "02 tag AI-native AND team",
    "03 tag AI-native org structure": "03 tag AI-native AND organizational structure",
    "04 tag AInative organization": "04 tag AInative AND organization",
    "05 tag AInative team": "05 tag AInative AND team",
    "06 tag AInative org structure": "06 tag AInative AND organizational structure",
    "07 API AI-native organization": "07 API Search: AI-native organization",
    "08 API AI-native team": "08 API Search: AI-native team",
    "09 API AI-native org structure": "09 API Search: AI-native organizational structure",
    "10 API AI native organization": "10 API Search: AI native organization",
    "11 API AI native team": "11 API Search: AI native team",
    "12 API AI native org structure": "12 API Search: AI native organizational structure",
}

LEGACY_WORKSHEET_NAMES: dict[str, str] = {
    "01_tag_ai-native_organization": "01 tag AI-native organization",
    "02_tag_ai-native_team": "02 tag AI-native team",
    "03_tag_ai-native_orgstructure": "03 tag AI-native org structure",
    "04_tag_ainative_organization": "04 tag AInative organization",
    "05_tag_ainative_team": "05 tag AInative team",
    "06_tag_ainative_orgstructure": "06 tag AInative org structure",
    "07_text_ai-native_organization": "07 API AI-native organization",
    "08_text_ai-native_team": "08 API AI-native team",
    "09_text_ai-native_orgstructure": "09 API AI-native org structure",
    "10_text_ai-native_organization": "10 API AI native organization",
    "11_text_ai-native_team": "11 API AI native team",
    "12_text_ai-native_orgstructure": "12 API AI native org structure",
}

CANONICAL_TO_LEGACY_WORKSHEET_NAMES: dict[str, str] = {
    canonical: legacy for legacy, canonical in LEGACY_WORKSHEET_NAMES.items()
}


def worksheet_display_name(sheet_name: str) -> str:
    return WORKSHEET_DISPLAY_NAMES.get(sheet_name, sheet_name)


def worksheet_lookup_names(sheet_name: str) -> tuple[str, ...]:
    legacy_name = CANONICAL_TO_LEGACY_WORKSHEET_NAMES.get(sheet_name)
    return (sheet_name, legacy_name) if legacy_name else (sheet_name,)


def run_retrieval(
        client: ForemClient,
        text_search_mode: TextSearchMode = "api_results",
        published_after: date | None = None,
        published_before: date | None = None,
        exclude_article_ids: set[int] | None = None,
) -> RetrievalResult:
    sheets: dict[str, list[ArticleRecord]] = {}
    full_cache: dict[int, dict[str, Any]] = {}
    tag_cache: dict[str, list[dict[str, Any]]] = {}
    failures: list[ArticleFailure] = []
    excluded = exclude_article_ids or set()

    for task in TASKS:
        LOGGER.info("Starting retrieval task %s", task.sheet_name)
        if task.kind == "tag_intersection":
            assert task.tags is not None
            articles = _run_tag_intersection(
                client,
                task.tags,
                failures,
                tag_cache,
                published_after=published_after,
                published_before=published_before,
                exclude_article_ids=excluded,
            )
            records = _records_from_articles(articles)
            sheets[task.sheet_name] = dedupe_records(records)
        else:
            assert task.query is not None and task.exact_match is not None
            records = _run_text_search(
                client,
                task.query,
                task.exact_match,
                full_cache,
                failures,
                text_search_mode,
                published_after=published_after,
                published_before=published_before,
                exclude_article_ids=excluded,
            )
            sheets[task.sheet_name] = dedupe_records(records)

    _fetch_full_articles_for_sheet_rows(
        client,
        sheets,
        full_cache,
        failures,
    )

    return RetrievalResult(
        sheets=sheets,
        full_articles=full_cache,
        failures=failures,
    )

def _run_tag_intersection(
        client: ForemClient,
        tags: tuple[str, str],
        failures: list[ArticleFailure],
        tag_cache: dict[str, list[dict[str, Any]]],
        published_after: date | None = None,
        published_before: date | None = None,
        exclude_article_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    left_tag, right_tag = (tag.lower() for tag in tags)
    left_articles = _get_cached_tag_articles(client, left_tag, failures, tag_cache)
    right_articles = _get_cached_tag_articles(client, right_tag, failures, tag_cache)
    excluded = exclude_article_ids or set()

    right_ids = {article.get("id") for article in right_articles if article.get("id") is not None}
    intersection = [
        article
        for article in left_articles
        if article.get("id") in right_ids
           and coerce_article_id(article) not in excluded
           and in_date_range(article, published_after, published_before)
    ]
    LOGGER.info(
        "Tag intersection %s AND %s produced %s rows",
        left_tag,
        right_tag,
        len(intersection),
    )
    return intersection


def _get_cached_tag_articles(
    client: ForemClient,
    tag: str,
    failures: list[ArticleFailure],
    tag_cache: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    if tag not in tag_cache:
        tag_cache[tag] = _fetch_all_tag_articles(client, tag, failures)
    return tag_cache[tag]


def _fetch_all_tag_articles(
    client: ForemClient,
    tag: str,
    failures: list[ArticleFailure],
    per_page: int = TAG_PER_PAGE,
) -> list[dict[str, Any]]:
    articles: list[dict[str, Any]] = []
    page = 1
    while True:
        if MAX_TAG_PAGES is not None and page > MAX_TAG_PAGES:
            LOGGER.warning(
                "Test page limit reached for tag=%s; stopping pagination",
                tag,
            )
            break

        try:
            page_articles = client.list_articles_by_tag(tag, page=page, per_page=per_page)
        except ForemAPIError as exc:
            failures.append(ArticleFailure(None, None, f"tag:{tag}:page:{page}", str(exc)))
            LOGGER.error("Stopping tag pagination for tag=%s page=%s: %s", tag, page, exc)
            break
        LOGGER.info("Tag page tag=%s page=%s returned %s rows", tag, page, len(page_articles))
        if not page_articles:
            break
        articles.extend(page_articles)
        page += 1
    return articles



def _run_text_search(
        client: ForemClient,
        query: str,
        exact_match: str,
        full_articles: dict[int, dict[str, Any]],
        failures: list[ArticleFailure],
        text_search_mode: TextSearchMode,
        published_after: date | None = None,
        published_before: date | None = None,
        exclude_article_ids: set[int] | None = None,
) -> list[ArticleRecord]:
    records: list[ArticleRecord] = []
    seen_candidates: set[str] = set()
    excluded = exclude_article_ids or set()
    date_samples = 0

    for _page, _per_page, articles in iter_search_article_pages(
            client, query, failures, "search"
    ):
        for article in articles:
            # 临时诊断：查看 API 实际返回的发布时间格式
            if date_samples < 5:
                LOGGER.info(
                    "DATE DEBUG query=%r id=%s published_at=%r "
                    "published_timestamp=%r readable_publish_date=%r parsed_date=%r",
                    query,
                    article.get("id"),
                    article.get("published_at"),
                    article.get("published_timestamp"),
                    article.get("readable_publish_date"),
                    parse_published_date(article),
                )
                date_samples += 1

            key = article_identity_key(article)
            if not key or key in seen_candidates:
                continue
            seen_candidates.add(key)

            article_id = coerce_article_id(article)
            if article_id is None:
                failures.append(
                    ArticleFailure(
                        None,
                        article_url(article),
                        f"search:{query}:full_article",
                        "Search result has no article id; cannot fetch full article for local verification.",
                    )
                )
                continue

            if article_id in excluded:
                continue

            if not in_date_range(article, published_after, published_before):
                continue

            if text_search_mode == "api_results":
                records.append(record_from_article(article))
                continue

            full_article = _get_full_article(
                client, article_id, full_articles, failures, f"search:{query}"
            )
            if full_article is None:
                continue

            if local_exact_match(full_article, exact_match):
                records.append(record_from_article(full_article))

    return records


def iter_search_article_pages(
    client: ForemClient,
    query: str,
    failures: list[ArticleFailure],
    stage_prefix: str,
) -> Iterable[tuple[int, int, list[dict[str, Any]]]]:
    page = 1
    per_page = SEARCH_PER_PAGE
    next_offset = 0
    using_fallback_page_size = False
    pages_fetched = 0

    while True:
        try:
            articles = client.search_articles(query=query, page=page, per_page=per_page)
        except ForemAPIError as exc:
            if (
                not using_fallback_page_size
                and per_page != SEARCH_FALLBACK_PER_PAGE
                and _is_rate_limit_error(exc)
            ):
                using_fallback_page_size = True
                per_page = SEARCH_FALLBACK_PER_PAGE
                page = next_offset // per_page + 1
                LOGGER.warning(
                    "Search query=%r hit rate limiting at offset=%s; continuing with per_page=%s from page=%s",
                    query,
                    next_offset,
                    per_page,
                    page,
                )
                continue
            failures.append(ArticleFailure(None, None, f"{stage_prefix}:{query}:page:{page}", str(exc)))
            LOGGER.error("Stopping search pagination for query=%r page=%s: %s", query, page, exc)
            break

        LOGGER.info(
            "Search page query=%r page=%s per_page=%s returned %s rows",
            query,
            page,
            per_page,
            len(articles),
        )
        if not articles:
            break

        pages_fetched += 1

        yield page, per_page, articles

        if MAX_SEARCH_PAGES is not None and pages_fetched >= MAX_SEARCH_PAGES:
            LOGGER.warning(
                "Test page limit reached for query=%r; stopping pagination",
                query,
            )
            break

        next_offset = max(next_offset, ((page - 1) * per_page) + len(articles))
        page += 1


def _is_rate_limit_error(exc: ForemAPIError) -> bool:
    return "429" in str(exc)


def _fetch_full_articles_for_sheet_rows(
    client: ForemClient,
    sheets: dict[str, list[ArticleRecord]],
    full_articles: dict[int, dict[str, Any]],
    failures: list[ArticleFailure],
) -> None:
    for sheet_name in WORKSHEET_NAMES:
        for record in sheets.get(sheet_name, []):
            if record.article_id is None:
                failures.append(
                    ArticleFailure(
                        None,
                        record.url,
                        f"{sheet_name}:full_article",
                        "Article row has no id; cannot fetch full article JSON or PDF.",
                    )
                )
                continue
            _get_full_article(client, record.article_id, full_articles, failures, f"{sheet_name}:full_article")


def _sheet_article_ids(sheets: dict[str, list[ArticleRecord]]) -> list[int]:
    seen: set[int] = set()
    article_ids: list[int] = []
    for sheet_name in WORKSHEET_NAMES:
        for record in sheets.get(sheet_name, []):
            if record.article_id is None or record.article_id in seen:
                continue
            seen.add(record.article_id)
            article_ids.append(record.article_id)
    return article_ids


def _get_full_article(
    client: ForemClient,
    article_id: int,
    full_articles: dict[int, dict[str, Any]],
    failures: list[ArticleFailure],
    stage: str,
) -> dict[str, Any] | None:
    if article_id in full_articles:
        return full_articles[article_id]
    try:
        article = client.get_article(article_id)
    except ForemAPIError as exc:
        failures.append(ArticleFailure(article_id, None, stage, str(exc)))
        LOGGER.error("Could not fetch full article id=%s stage=%s: %s", article_id, stage, exc)
        return None
    full_articles[article_id] = article
    return article


def _records_from_articles(articles: Iterable[dict[str, Any]]) -> list[ArticleRecord]:
    return [record_from_article(article) for article in articles]


def record_from_article(article: dict[str, Any]) -> ArticleRecord:
    return ArticleRecord(
        platform="DEV",
        title=str(article.get("title") or ""),
        url=article_url(article) or "",
        article_id=coerce_article_id(article),
        source_article=article,
    )


def dedupe_records(records: Iterable[ArticleRecord]) -> list[ArticleRecord]:
    seen: set[str] = set()
    output: list[ArticleRecord] = []
    for record in records:
        key = record_identity_key(record)
        if not key or key in seen:
            continue
        seen.add(key)
        output.append(record)
    return output


def record_identity_key(record: ArticleRecord) -> str:
    if record.article_id is not None:
        return f"id:{record.article_id}"
    return f"url:{normalize_url(record.url)}" if record.url else ""


def article_identity_key(article: dict[str, Any]) -> str:
    article_id = coerce_article_id(article)
    if article_id is not None:
        return f"id:{article_id}"
    url = article_url(article)
    return f"url:{normalize_url(url)}" if url else ""


def coerce_article_id(article: dict[str, Any]) -> int | None:
    value = article.get("id")
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def article_url(article: dict[str, Any]) -> str | None:
    url = article.get("url") or article.get("canonical_url")
    if url is None:
        return None
    return str(url)


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            path,
            query,
            "",
        )
    )


def tags_text(article: dict[str, Any]) -> str:
    tag_list = article.get("tag_list")
    if isinstance(tag_list, list):
        return " ".join(str(tag) for tag in tag_list)
    if isinstance(tag_list, str):
        return tag_list

    tags = article.get("tags")
    if isinstance(tags, list):
        return " ".join(str(tag) for tag in tags)
    if isinstance(tags, str):
        return tags
    return ""


def local_exact_match(article: dict[str, Any], exact_phrase: str) -> bool:
    combined = "\n".join(
        [
            str(article.get("title") or ""),
            str(article.get("description") or ""),
            tags_text(article),
            str(article.get("body_markdown") or ""),
            html_to_text(str(article.get("body_html") or "")),
        ]
    )
    return build_exact_phrase_pattern(exact_phrase).search(combined) is not None


def build_exact_phrase_pattern(exact_phrase: str) -> re.Pattern[str]:
    tokens = exact_phrase.split()
    pattern = r"\s+".join(re.escape(token) for token in tokens)
    return re.compile(rf"(?<![A-Za-z0-9]){pattern}(?![A-Za-z0-9])", re.IGNORECASE)


def html_to_text(html: str) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    return soup.get_text(separator=" ", strip=True)

def parse_published_date(article: dict[str, Any]) -> date | None:
    raw = (
            article.get("published_at")
            or article.get("published_timestamp")
            or article.get("readable_publish_date")
    )
    if not raw:
        return None
    text = str(raw).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%b %d, %Y", "%b %d"):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(year=2026).date() if fmt == "%b %d" else dt.date()
        except ValueError:
            continue
    return None


def in_date_range(
        article: dict[str, Any],
        published_after: date | None,
        published_before: date | None,
        *,
        keep_unknown_date: bool = False,
) -> bool:
    pub_date = parse_published_date(article)
    if pub_date is None:
        return keep_unknown_date
    if published_after is not None and pub_date < published_after:
        return False
    if published_before is not None and pub_date > published_before:
        return False
    return True