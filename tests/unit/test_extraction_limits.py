import pytest

from services.website_fetch_service import ExtractionLimitError, WebsiteContentExtractor


def extract(html: str, **kwargs):
    return WebsiteContentExtractor(**kwargs).extract(
        html.encode(), "https://example.com/", "https://example.com/"
    )


def test_nested_list_text_occurs_once():
    depth = 60
    page = extract("<main>" + "<ul><li>x" * depth + "</li></ul>" * depth + "</main>")
    # Duplicate paragraphs may collapse, but ancestor text must never be repeated.
    assert len(page.content) <= depth * 2


@pytest.mark.parametrize(
    "html", ["<div>" * 130 + "x" + "</div>" * 130, "<p>x</p>" * 10_000], ids=["depth", "nodes"]
)
def test_html_complexity_rejected_before_unbounded_tree(html):
    with pytest.raises(ExtractionLimitError):
        extract(html)


def test_content_budget_preserves_inline_text_and_reports_truncation():
    page = extract(
        "<main><p>Hello <b>world</b>.</p><p>" + "x" * 500 + "</p></main>", maximum_content_chars=100
    )
    assert "Hello world ." in page.content
    assert len(page.content) <= 100
    assert page.content_truncated
    assert "省略" in page.to_prompt_text()


def test_div_text_and_nested_boilerplate():
    page = extract(
        '<main><div>Article <span>text</span></div><div class="cookie"><div class="cookie">omit</div></div></main>'
    )
    assert page.content == "Article text"


def test_metadata_collections_and_compound_json_are_bounded():
    meta = "".join(f'<meta property="og:k{i}" content="value">' for i in range(150))
    data = '<script type="application/ld+json">{"@type":{"bad":[]},"offers":{"price":{"bad":[]}},"mainEntity":[{"name":{"bad":[]}}]}</script>'
    page = extract("<html><head>" + meta + data + "</head><body><p>ok</p></body></html>")
    assert len(page.metadata.open_graph) <= 50
    assert page.metadata.structured_data == ()


def test_deep_json_is_skipped_not_stringified():
    page = extract(
        '<script type="application/ld+json">'
        + "[" * 1100
        + "0"
        + "]" * 1100
        + "</script><main><p>ok</p></main>"
    )
    assert page.content == "ok"
    assert page.metadata.structured_data == ()


@pytest.mark.parametrize("tag", ["li", "p"])
def test_omitted_optional_end_tags_are_not_deep_nesting(tag):
    body = "".join(f"<{tag}>Item {i}" for i in range(150))
    page = extract("<main><ul>" + body + "</ul></main>")
    assert page.content.splitlines() == [f"Item {i}" for i in range(150)]


@pytest.mark.parametrize("wrapper", ["aside", 'div class="cookie"'])
def test_root_inside_excluded_ancestor_is_not_selected(wrapper):
    close = wrapper.split()[0]
    page = extract(
        f"<body><{wrapper}><article><p>Related teaser</p></article></{close}>"
        "<article><p>Main article</p></article></body>"
    )
    assert page.content == "Main article"
