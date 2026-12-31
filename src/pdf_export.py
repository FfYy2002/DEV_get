"""Full article HTML-to-PDF export."""

from __future__ import annotations

import html
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

LOGGER = logging.getLogger(__name__)


@dataclass
class PDFResult:
    article_id: int
    path: Path | None
    success: bool
    reason: str | None = None


def export_article_pdf(article: dict[str, Any], output_dir: Path) -> PDFResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    article_id = int(article["id"])
    pdf_path = output_dir / f"DEV_{article_id}_{safe_slug(article)}.pdf"
    html_text = build_article_html(article)

    try:
        _write_pdf_with_playwright(html_text, pdf_path)
        return PDFResult(article_id=article_id, path=pdf_path, success=True)
    except Exception as playwright_exc:  # noqa: BLE001 - keep fallback broad and logged.
        LOGGER.warning("Playwright PDF export failed for article %s: %s", article_id, playwright_exc)

    try:
        _write_pdf_with_weasyprint(html_text, pdf_path)
        return PDFResult(article_id=article_id, path=pdf_path, success=True)
    except Exception as weasy_exc:  # noqa: BLE001 - export must continue article-by-article.
        LOGGER.error("PDF export failed for article %s: %s", article_id, weasy_exc)
        return PDFResult(
            article_id=article_id,
            path=None,
            success=False,
            reason=f"Playwright and WeasyPrint failed; last error: {weasy_exc}",
        )


def export_article_pdfs(articles: list[dict[str, Any]], output_dir: Path) -> dict[int, PDFResult]:
    output_dir.mkdir(parents=True, exist_ok=True)
    results: dict[int, PDFResult] = {}
    total = len(articles)
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                for index, article in enumerate(articles, start=1):
                    article_id = int(article["id"])
                    pdf_path = output_dir / f"DEV_{article_id}_{safe_slug(article)}.pdf"
                    if index == 1 or index % 100 == 0 or index == total:
                        LOGGER.info("Exporting article PDF %s/%s id=%s", index, total, article_id)
                    try:
                        _write_pdf_with_browser(browser, build_article_html(article), pdf_path)
                        results[article_id] = PDFResult(article_id=article_id, path=pdf_path, success=True)
                    except Exception as playwright_exc:  # noqa: BLE001
                        LOGGER.warning(
                            "Playwright PDF export failed for article %s: %s",
                            article_id,
                            playwright_exc,
                        )
                        results[article_id] = _export_pdf_with_fallback(article, pdf_path, str(playwright_exc))
            finally:
                browser.close()
    except Exception as browser_exc:  # noqa: BLE001
        LOGGER.warning("Could not start shared Playwright browser for PDF export: %s", browser_exc)
        for article in articles:
            article_id = int(article["id"])
            if article_id not in results:
                results[article_id] = export_article_pdf(article, output_dir)
    return results


def _export_pdf_with_fallback(article: dict[str, Any], pdf_path: Path, first_error: str) -> PDFResult:
    article_id = int(article["id"])
    try:
        _write_pdf_with_weasyprint(build_article_html(article), pdf_path)
        return PDFResult(article_id=article_id, path=pdf_path, success=True)
    except Exception as weasy_exc:  # noqa: BLE001
        LOGGER.error("PDF export failed for article %s: %s", article_id, weasy_exc)
        return PDFResult(
            article_id=article_id,
            path=None,
            success=False,
            reason=f"Playwright failed: {first_error}; WeasyPrint failed: {weasy_exc}",
        )


def build_article_html(article: dict[str, Any]) -> str:
    body_html = str(article.get("body_html") or "")
    if not body_html and article.get("body_markdown"):
        body_html = _markdown_to_html(str(article.get("body_markdown") or ""))

    body_html = _clean_body_html(body_html)
    headings = extract_headings(body_html)
    metadata = _metadata(article)
    toc = "\n".join(
        f"<li class='toc-h{level}'>{html.escape(text)}</li>" for level, text in headings
    ) or "<li>No headings found</li>"

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <base href="https://dev.to/">
  <title>{html.escape(metadata["title"])}</title>
  <style>
    @page {{
      size: A4;
      margin: 18mm 16mm 20mm 16mm;
      @bottom-center {{
        content: "Page " counter(page) " of " counter(pages);
        font: 9px Arial, sans-serif;
        color: #666;
      }}
    }}
    body {{
      color: #1f2933;
      font-family: Arial, Helvetica, sans-serif;
      font-size: 11.2pt;
      line-height: 1.55;
      overflow-wrap: anywhere;
    }}
    h1, h2, h3, h4, h5, h6 {{
      color: #111827;
      line-height: 1.25;
      page-break-after: avoid;
    }}
    h1 {{ font-size: 22pt; margin: 0 0 8px; }}
    h2 {{ font-size: 17pt; margin-top: 24px; }}
    h3 {{ font-size: 14pt; margin-top: 20px; }}
    h4, h5, h6 {{ font-size: 12pt; margin-top: 16px; }}
    a {{ color: #0f5e9c; text-decoration: none; }}
    pre {{
      background: #f4f6f8;
      border: 1px solid #d8dee4;
      border-radius: 4px;
      padding: 10px;
      white-space: pre-wrap;
      word-break: break-word;
      overflow-wrap: anywhere;
      font-size: 9.2pt;
      line-height: 1.45;
    }}
    code {{
      background: #f4f6f8;
      border-radius: 3px;
      font-family: Consolas, "Liberation Mono", monospace;
      font-size: 0.92em;
      padding: 1px 3px;
      overflow-wrap: anywhere;
    }}
    pre code {{ padding: 0; background: transparent; }}
    blockquote {{
      border-left: 4px solid #b8c3cf;
      color: #3d4852;
      margin-left: 0;
      padding-left: 12px;
    }}
    table {{
      border-collapse: collapse;
      margin: 14px 0;
      width: 100%;
      table-layout: fixed;
      word-break: break-word;
    }}
    th, td {{ border: 1px solid #cfd8e3; padding: 6px; vertical-align: top; }}
    th {{ background: #eef3f8; }}
    img {{
      display: block;
      max-width: 100%;
      height: auto;
      margin: 10px 0 4px;
    }}
    figure {{ margin: 14px 0; }}
    figcaption, .image-note {{
      color: #64748b;
      font-size: 9pt;
      margin-bottom: 10px;
      overflow-wrap: anywhere;
    }}
    .meta {{
      border-top: 1px solid #d8dee4;
      border-bottom: 1px solid #d8dee4;
      color: #425466;
      font-size: 10pt;
      margin: 12px 0 20px;
      padding: 9px 0;
    }}
    .meta div {{ margin: 2px 0; }}
    .toc {{
      background: #f7f9fb;
      border: 1px solid #d8dee4;
      border-radius: 4px;
      margin: 18px 0 24px;
      padding: 12px 16px;
      page-break-inside: avoid;
    }}
    .toc h2 {{ font-size: 13pt; margin: 0 0 8px; }}
    .toc ol {{ margin: 0; padding-left: 18px; }}
    .toc li {{ margin: 2px 0; }}
    .toc-h2 {{ margin-left: 12px; }}
    .toc-h3 {{ margin-left: 24px; }}
    .toc-h4 {{ margin-left: 36px; }}
    .toc-h5 {{ margin-left: 48px; }}
    .toc-h6 {{ margin-left: 60px; }}
  </style>
</head>
<body>
  <h1>{html.escape(metadata["title"])}</h1>
  <section class="meta">
    <div><strong>Author:</strong> {html.escape(metadata["author"])}</div>
    <div><strong>Published:</strong> {html.escape(metadata["published"])}</div>
    <div><strong>DEV URL:</strong> {link_or_blank(metadata["dev_url"])}</div>
    <div><strong>Canonical URL:</strong> {link_or_blank(metadata["canonical_url"])}</div>
    <div><strong>Tags:</strong> {html.escape(metadata["tags"])}</div>
  </section>
  <section class="toc">
    <h2>Article Structure</h2>
    <ol>{toc}</ol>
  </section>
  <main>{body_html}</main>
</body>
</html>"""


def extract_headings(body_html: str) -> list[tuple[int, str]]:
    soup = BeautifulSoup(body_html, "html.parser")
    headings: list[tuple[int, str]] = []
    for heading in soup.find_all(re.compile(r"^h[1-6]$")):
        level = int(heading.name[1])
        text = heading.get_text(" ", strip=True)
        if text:
            headings.append((level, text))
    return headings


def safe_slug(article: dict[str, Any], max_length: int = 80) -> str:
    raw = str(article.get("slug") or article.get("title") or "article")
    raw = raw.strip().lower()
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw)
    safe = re.sub(r"\s+", "_", safe)
    safe = re.sub(r"_+", "_", safe).strip("._ ")
    return (safe or "article")[:max_length].rstrip("._ ")


def link_or_blank(url: str) -> str:
    if not url:
        return ""
    escaped = html.escape(url)
    return f'<a href="{escaped}">{escaped}</a>'


def _metadata(article: dict[str, Any]) -> dict[str, str]:
    user = article.get("user") if isinstance(article.get("user"), dict) else {}
    name = str(user.get("name") or "")
    username = str(user.get("username") or "")
    author = f"{name} (@{username})" if name and username else name or (f"@{username}" if username else "")
    return {
        "title": str(article.get("title") or ""),
        "author": author,
        "published": str(
            article.get("published_at")
            or article.get("published_timestamp")
            or article.get("readable_publish_date")
            or ""
        ),
        "dev_url": str(article.get("url") or ""),
        "canonical_url": str(article.get("canonical_url") or ""),
        "tags": _format_tags(article),
    }


def _format_tags(article: dict[str, Any]) -> str:
    tag_list = article.get("tag_list")
    if isinstance(tag_list, list):
        return ", ".join(str(tag) for tag in tag_list)
    if isinstance(tag_list, str):
        return tag_list

    tags = article.get("tags")
    if isinstance(tags, list):
        return ", ".join(str(tag) for tag in tags)
    if isinstance(tags, str):
        return tags
    return ""


def _clean_body_html(body_html: str) -> str:
    soup = BeautifulSoup(body_html or "", "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    for img in soup.find_all("img"):
        src = img.get("src") or ""
        alt = img.get("alt") or "Image"
        note = soup.new_tag("div", attrs={"class": "image-note"})
        note.string = f"Image: {alt} - {_short_reference(src)}" if src else f"Image: {alt}"
        img.replace_with(note)
    for anchor in soup.find_all("a"):
        href = str(anchor.get("href") or "")
        if href.startswith("data:") or len(href) > 2048:
            anchor.attrs.pop("href", None)
    return str(soup)


def _short_reference(value: str, max_length: int = 240) -> str:
    if len(value) <= max_length:
        return value
    return value[: max_length - 3] + "..."


def _markdown_to_html(markdown_text: str) -> str:
    import markdown

    return markdown.markdown(
        markdown_text,
        extensions=["extra", "fenced_code", "tables", "sane_lists"],
        output_format="html5",
    )


def _write_pdf_with_playwright(html_text: str, output_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            _write_pdf_with_browser(browser, html_text, output_path)
        finally:
            browser.close()


def _write_pdf_with_browser(browser: Any, html_text: str, output_path: Path) -> None:
    page = browser.new_page()
    try:
        page.set_content(html_text, wait_until="domcontentloaded", timeout=30000)
        timeout_ms = int(os.getenv("PDF_NETWORK_IDLE_TIMEOUT_MS", "0"))
        if timeout_ms > 0:
            try:
                page.wait_for_load_state("networkidle", timeout=timeout_ms)
            except Exception:  # noqa: BLE001 - slow images should not block the PDF.
                pass
        page.evaluate(
            """() => {
              for (const img of Array.from(document.images)) {
                if (img.complete && img.naturalWidth === 0) {
                  const div = document.createElement('div');
                  div.className = 'image-note';
                  div.textContent = `Image unavailable: ${img.alt || 'Image'} - ${img.currentSrc || img.src}`;
                  img.replaceWith(div);
                }
              }
            }"""
        )
        page.pdf(
            path=str(output_path),
            format="A4",
            margin={"top": "18mm", "right": "16mm", "bottom": "20mm", "left": "16mm"},
            print_background=True,
            display_header_footer=False,
        )
    finally:
        page.close()


def _write_pdf_with_weasyprint(html_text: str, output_path: Path) -> None:
    from weasyprint import HTML

    HTML(string=html_text, base_url="https://dev.to").write_pdf(output_path)
