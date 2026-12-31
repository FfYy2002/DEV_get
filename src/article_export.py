"""Raw JSON and PDF export orchestration."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .pdf_export import PDFResult, export_article_pdf
from .pdf_export import export_article_pdfs
from .retrieval import ArticleFailure


@dataclass
class ArticleExportResult:
    raw_paths: dict[int, Path] = field(default_factory=dict)
    pdf_results: dict[int, PDFResult] = field(default_factory=dict)
    failures: list[ArticleFailure] = field(default_factory=list)

    @property
    def pdf_success_count(self) -> int:
        return sum(1 for result in self.pdf_results.values() if result.success)


def export_articles(full_articles: dict[int, dict[str, Any]], output_dir: Path) -> ArticleExportResult:
    raw_dir = output_dir / "raw"
    pdf_dir = output_dir / "pdf"
    raw_dir.mkdir(parents=True, exist_ok=True)
    pdf_dir.mkdir(parents=True, exist_ok=True)

    result = ArticleExportResult()
    for article_id in sorted(full_articles):
        article = full_articles[article_id]
        raw_path = raw_dir / f"article_{article_id}.json"
        with raw_path.open("w", encoding="utf-8") as handle:
            json.dump(article, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        result.raw_paths[article_id] = raw_path

    pdf_results = export_article_pdfs([full_articles[article_id] for article_id in sorted(full_articles)], pdf_dir)
    for article_id in sorted(full_articles):
        article = full_articles[article_id]
        pdf_result = pdf_results.get(article_id) or export_article_pdf(article, pdf_dir)
        result.pdf_results[article_id] = pdf_result
        if not pdf_result.success:
            result.failures.append(
                ArticleFailure(
                    article_id=article_id,
                    url=str(article.get("url") or article.get("canonical_url") or ""),
                    stage="pdf_export",
                    reason=pdf_result.reason or "PDF export failed.",
                )
            )

    return result
