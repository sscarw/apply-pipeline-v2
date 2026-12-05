import pytest

from apply_pipeline.adapters.sources.text import (
    clean_text,
    html_to_text,
    inner_html_by_attribute,
    inner_html_by_id,
)


def test_paragraphs_and_lists_become_lines() -> None:
    html = "<p>Що робити</p><ul><li>Python</li><li>FastAPI</li></ul><p>Далі</p>"

    assert html_to_text(html) == "Що робити\n\n- Python\n\n- FastAPI\n\nДалі"


def test_entities_and_non_breaking_spaces_are_decoded() -> None:
    assert html_to_text("<p>від&nbsp;$600 &amp; бонуси</p>") == "від $600 & бонуси"


def test_inline_tags_keep_words_together() -> None:
    assert html_to_text("<p><strong>Office</strong>-based — <em>Lviv</em></p>") == (
        "Office-based — Lviv"
    )


def test_scripts_and_styles_are_dropped() -> None:
    html = "<style>p{}</style><p>Текст</p><script>alert(1)</script>"

    assert html_to_text(html) == "Текст"


def test_line_breaks_split_lines() -> None:
    assert html_to_text("перший<br>другий<br/>третій") == "перший\nдругий\nтретій"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  a   b  \n\n\n\n c ", "a b\n\nc"),
        ("a\xa0\xa0b", "a b"),
        ("\n\n", ""),
    ],
    ids=["spaces-and-blank-lines", "non-breaking-space", "only-blank"],
)
def test_clean_text(raw: str, expected: str) -> None:
    assert clean_text(raw) == expected


def test_inner_html_includes_nested_elements_of_the_same_tag() -> None:
    html = '<div id="a"><div id="b">x</div><p>y</p></div><div>z</div>'

    assert inner_html_by_id(html, "a") == '<div id="b">x</div><p>y</p>'


def test_inner_html_of_a_missing_or_unclosed_element_is_none() -> None:
    assert inner_html_by_id("<div>x</div>", "a") is None
    assert inner_html_by_id('<div id="a"><div>x</div>', "a") is None


def test_inner_html_by_attribute_matches_the_whole_attribute_name() -> None:
    html = '<div data-id="a">wrong</div><div itemprop="description"><p>right</p></div>'

    assert inner_html_by_id(html, "a") is None
    assert inner_html_by_attribute(html, "itemprop", "description") == "<p>right</p>"
