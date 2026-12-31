"""Strict allowlist HTML sanitizer for third-party job descriptions.

Removes embedded iframes (e.g., YouTube), scripts, styles, SVGs, forms, tracking
pixels, inline styles, and event handlers while preserving clean readable formatting.
"""
from __future__ import annotations

import html
from html.parser import HTMLParser
from urllib.parse import urlparse

_ALLOWED_TAGS = frozenset({
    "p", "br", "hr",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "li", "dl", "dt", "dd",
    "strong", "b", "em", "i", "u", "s",
    "code", "pre", "blockquote",
    "a", "span", "div",
    "table", "thead", "tbody", "tr", "th", "td",
})

_VOID_TAGS = frozenset({"br", "hr"})

# Tags whose entire subtree (including inner text) is dropped.
_DROP_CONTENT_TAGS = frozenset({
    "script", "style", "iframe", "frame", "frameset",
    "object", "embed", "applet", "svg", "math",
    "noscript", "template", "head", "title",
    "form", "select", "textarea", "button",
})

_ALLOWED_SCHEMES = frozenset({"http", "https", "mailto"})


def _safe_href(raw: str | None) -> str:
    if not raw:
        return ""
    # Strip ASCII control chars & surrounding whitespace to block scheme obfuscation.
    cleaned = "".join(ch for ch in raw if ord(ch) >= 32 and ord(ch) != 127).strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        return ""
    return cleaned


class _DescriptionSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._drop_stack: list[str] = []
        self._open_tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self._drop_stack:
            if t in _DROP_CONTENT_TAGS:
                self._drop_stack.append(t)
            return
        if t in _DROP_CONTENT_TAGS:
            self._drop_stack.append(t)
            return
        if t not in _ALLOWED_TAGS:
            return
        if t in _VOID_TAGS:
            self._parts.append(f"<{t}>")
            return
        if t == "a":
            href = ""
            for k, v in attrs:
                if k.lower() == "href":
                    href = _safe_href(v)
                    break
            if href:
                safe_url = html.escape(href, quote=True)
                self._parts.append(f'<a href="{safe_url}" target="_blank" rel="noopener noreferrer">')
                self._open_tags.append("a")
            return
        self._parts.append(f"<{t}>")
        self._open_tags.append(t)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self._drop_stack:
            return
        if t in _VOID_TAGS:
            self._parts.append(f"<{t}>")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._drop_stack:
            if t in self._drop_stack:
                # Pop back to the matching dropped container tag
                while self._drop_stack:
                    popped = self._drop_stack.pop()
                    if popped == t:
                        break
            return
        if t not in _ALLOWED_TAGS or t in _VOID_TAGS:
            return
        if t in self._open_tags:
            while self._open_tags:
                popped = self._open_tags.pop()
                self._parts.append(f"</{popped}>")
                if popped == t:
                    break

    def handle_data(self, data: str) -> None:
        if self._drop_stack or not data:
            return
        self._parts.append(html.escape(data, quote=False))

    def get_html(self) -> str:
        while self._open_tags:
            self._parts.append(f"</{self._open_tags.pop()}>")
        return "".join(self._parts)


def sanitize_description_html(raw_html: str) -> str:
    """Return allowlist-sanitized HTML safe for display inside job_detail.html."""
    if not raw_html:
        return ""
    parser = _DescriptionSanitizer()
    parser.feed(raw_html)
    parser.close()
    return parser.get_html()
