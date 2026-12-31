from src.retrieval import (
    TASKS,
    WORKSHEET_NAMES,
    ArticleRecord,
    RetrievalResult,
    dedupe_records,
    local_exact_match,
    normalize_url,
    run_retrieval,
)


def test_tasks_are_exactly_twelve_and_ordered():
    assert len(TASKS) == 12
    assert WORKSHEET_NAMES == (
        "01 tag AI-native organization",
        "02 tag AI-native team",
        "03 tag AI-native org structure",
        "04 tag AInative organization",
        "05 tag AInative team",
        "06 tag AInative org structure",
        "07 API AI-native organization",
        "08 API AI-native team",
        "09 API AI-native org structure",
        "10 API AI native organization",
        "11 API AI native team",
        "12 API AI native org structure",
    )


def test_local_exact_match_respects_hyphen_form():
    article = {
        "title": "Building an AI-native organization",
        "description": "",
        "tag_list": [],
        "body_markdown": "",
        "body_html": "",
    }
    assert local_exact_match(article, "AI-native organization")
    assert not local_exact_match(article, "AI native organization")


def test_local_exact_match_allows_multiple_whitespace_and_case():
    article = {
        "title": "",
        "description": "AI NATIVE\n\nOrganizational Structure",
        "tag_list": [],
        "body_markdown": "",
        "body_html": "",
    }
    assert local_exact_match(article, "AI native Organizational Structure")


def test_dedupe_records_prefers_article_id_then_normalized_url():
    records = [
        ArticleRecord("DEV", "A", "https://dev.to/a", 1, {}),
        ArticleRecord("DEV", "A again", "https://dev.to/a?x=1", 1, {}),
        ArticleRecord("DEV", "B", "HTTPS://DEV.TO/b/", None, {}),
        ArticleRecord("DEV", "B again", "https://dev.to/b", None, {}),
    ]
    assert [record.title for record in dedupe_records(records)] == ["A", "B"]


def test_normalize_url_removes_fragment_sorts_query_and_trailing_slash():
    assert normalize_url("HTTPS://DEV.TO/path/?b=2&a=1#frag") == "https://dev.to/path?a=1&b=2"


class FakeClient:
    def list_articles_by_tag(self, tag, page, per_page):
        return []

    def search_articles(self, query, page, per_page):
        if page == 1:
            return [{"id": 1, "title": f"{query} result", "url": "https://dev.to/a"}]
        return []

    def get_article(self, article_id):
        return {"id": article_id, "title": "Full", "url": "https://dev.to/a", "body_html": "<p>No exact phrase</p>"}


def test_api_results_mode_keeps_search_candidates_without_exact_match():
    result = run_retrieval(FakeClient(), text_search_mode="api_results")
    assert isinstance(result, RetrievalResult)
    assert len(result.sheets["07 API AI-native organization"]) == 1
    assert result.full_articles[1]["title"] == "Full"


def test_verified_exact_mode_filters_search_candidates():
    result = run_retrieval(FakeClient(), text_search_mode="verified_exact")
    assert len(result.sheets["07 API AI-native organization"]) == 0


class PaginatedSearchClient:
    def __init__(self):
        self.search_calls = []

    def list_articles_by_tag(self, tag, page, per_page):
        return []

    def search_articles(self, query, page, per_page):
        self.search_calls.append((query, page, per_page))
        if page > 2:
            return []
        article_id = len(self.search_calls)
        return [{"id": article_id, "title": f"{query} page {page}", "url": f"https://dev.to/{article_id}"}]

    def get_article(self, article_id):
        return {"id": article_id, "title": f"Full {article_id}", "url": f"https://dev.to/{article_id}"}


def test_text_search_paginates_until_empty_page():
    client = PaginatedSearchClient()
    result = run_retrieval(client, text_search_mode="api_results")

    first_query = "AI-native organization"
    assert len(result.sheets["07 API AI-native organization"]) == 2
    assert [call for call in client.search_calls if call[0] == first_query] == [
        (first_query, 1, 30),
        (first_query, 2, 30),
        (first_query, 3, 30),
    ]
