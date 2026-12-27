"""Small standard-library HTML extractor for links, metadata and visible text."""

from __future__ import annotations

from html.parser import HTMLParser
import re

_SKIP = frozenset({'script', 'style', 'noscript', 'svg', 'template'})
_BLOCKS = frozenset({'br', 'p', 'div', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'section', 'article', 'header', 'footer'})
_SPACE = re.compile(r'\s+')


class HtmlDocument(HTMLParser):
    """Extract anchors, meta tags, title and visible text in one pass."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.meta: dict[str, str] = {}
        self._title_parts: list[str] = []
        self._text_parts: list[str] = []
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attributes = {key.lower(): value or '' for key, value in attrs}
        if tag in _SKIP:
            self._skip_depth += 1
            return
        if tag == 'a':
            href = attributes.get('href', '').strip()
            if href:
                self.links.append(href)
        elif tag == 'meta':
            key = (attributes.get('property') or attributes.get('name') or '').strip().lower()
            content = attributes.get('content', '')
            if key and content and key not in self.meta:
                self.meta[key] = content
        elif tag == 'title':
            self._in_title = True
        if tag in _BLOCKS:
            self._text_parts.append('\n')

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _SKIP and self._skip_depth:
            self._skip_depth -= 1
            return
        if tag == 'title':
            self._in_title = False
        if tag in _BLOCKS:
            self._text_parts.append('\n')

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self._title_parts.append(data)
        elif data.strip():
            self._text_parts.append(data.strip())

    @property
    def title(self) -> str:
        return _SPACE.sub(' ', ' '.join(self._title_parts)).strip()

    @property
    def description(self) -> str:
        return str(self.meta.get('og:description') or self.meta.get('description') or '').strip()

    @property
    def visible_text(self) -> str:
        lines = [' '.join(part.split()) for part in ''.join(self._text_parts).split('\n')]
        return '\n'.join(line for line in lines if line)

    @property
    def page_title(self) -> str:
        return str(self.meta.get('og:title') or self.title).strip()


def parse_html(payload: bytes | str) -> HtmlDocument:
    text = payload.decode('utf-8', errors='replace') if isinstance(payload, bytes) else payload
    document = HtmlDocument()
    try:
        document.feed(text)
        document.close()
    except Exception as exc:  # malformed markup must not crash the import stage
        raise ValueError(f'invalid HTML: {exc}') from exc
    return document
