from src.pdf_export import extract_headings, safe_slug


def test_extract_headings_in_order():
    html = "<h2>Intro</h2><p>x</p><h3>Detail</h3><h1>Top</h1>"
    assert extract_headings(html) == [(2, "Intro"), (3, "Detail"), (1, "Top")]


def test_safe_slug_replaces_illegal_characters_and_limits_length():
    article = {"title": 'A/B:C*D?E"F<G>H|I' * 20}
    slug = safe_slug(article, max_length=30)
    assert len(slug) <= 30
    assert not any(ch in slug for ch in '<>:"/\\|?*')
