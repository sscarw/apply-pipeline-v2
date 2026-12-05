"""Turn vacancy HTML into the plain text the judge and the hash work on."""

import re
from html.parser import HTMLParser

BLOCK_TAGS = frozenset(
    {"p", "div", "br", "ul", "ol", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}
)
SKIPPED_TAGS = frozenset({"script", "style"})
MANY_BLANK_LINES = re.compile(r"\n{3,}")


class _TextCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIPPED_TAGS:
            self._skipping += 1
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")
            if tag == "li":
                self.parts.append("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIPPED_TAGS:
            self._skipping = max(0, self._skipping - 1)
        elif tag in BLOCK_TAGS and tag != "br":
            # <br/> arrives as a start tag and an end tag; one line break is enough.
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """Block tags become line breaks, list items get "- ", entities are decoded."""
    collector = _TextCollector()
    collector.feed(html)
    collector.close()
    return clean_text("".join(collector.parts))


def inner_html_by_id(html: str, element_id: str) -> str | None:
    """The HTML inside the element with this id, nested elements of the same tag included."""
    return inner_html_by_attribute(html, "id", element_id)


def inner_html_by_attribute(html: str, name: str, value: str) -> str | None:
    """The HTML inside the first element whose attribute `name` equals `value`."""
    pattern = rf'<([a-zA-Z][a-zA-Z0-9]*)\b[^>]*\s{re.escape(name)}="{re.escape(value)}"[^>]*>'
    start = re.search(pattern, html)
    if start is None:
        return None

    tag = start.group(1)
    depth = 1
    for edge in re.finditer(rf"<{tag}\b|</{tag}\s*>", html[start.end() :], re.IGNORECASE):
        depth += -1 if edge.group(0).startswith("</") else 1
        if depth == 0:
            return html[start.end() : start.end() + edge.start()]
    return None


def clean_text(text: str) -> str:
    """Trim every line, squeeze spaces (also non-breaking) and keep at most one blank line."""
    lines = (" ".join(line.split()) for line in text.splitlines())
    joined = "\n".join(lines)
    return MANY_BLANK_LINES.sub("\n\n", joined).strip()
