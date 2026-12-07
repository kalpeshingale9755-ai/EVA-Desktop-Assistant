"""Turn a raw Gmail message payload into plain, safe text. Pure functions, no network.

Rules: never fetch remote content, never run scripts, never open attachments.
Everything returned is untrusted text from the outside world.
"""
from __future__ import annotations

import base64
import binascii
import re
from html.parser import HTMLParser

from eva.mail.mail_types import AttachmentInfo

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")      # keeps \t and \n (and \r is removed below)
_WROTE = re.compile(r"^\s*On .{5,200} wrote:\s*$", re.IGNORECASE)
_BLOCK_TAGS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote"}


def decode_b64url(data: str) -> str:
    """Gmail gives body data as base64url. Bad data gives '' instead of crashing."""
    if not data:
        return ""
    try:
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (binascii.Error, ValueError):
        return ""
    return raw.decode("utf-8", errors="replace")


def sanitize(text: str) -> str:
    """Remove control characters (for example terminal escape codes) and tidy blank lines."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


class _HtmlToText(HTMLParser):
    """Minimal HTML to text. Skips script/style/head. Never loads anything."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head", "title"):
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head", "title"):
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self._parts.append(data)

    def text(self) -> str:
        return "".join(self._parts)


def html_to_text(html: str) -> str:
    parser = _HtmlToText()
    try:
        parser.feed(html)
        parser.close()
    except Exception:           # broken HTML must never crash EVA
        pass
    return parser.text()


def strip_quoted(text: str) -> str:
    """Cut the quoted history out of a reply: '> ...' lines and everything after 'On ... wrote:'."""
    kept: list[str] = []
    for line in text.split("\n"):
        if _WROTE.match(line):
            break
        if line.lstrip().startswith(">"):
            continue
        kept.append(line)
    return "\n".join(kept)


def _walk(part: dict, plain: list[str], html: list[str], atts: list[AttachmentInfo]) -> None:
    mime = part.get("mimeType", "")
    filename = part.get("filename", "") or ""
    body = part.get("body", {}) or {}

    if filename:
        atts.append(AttachmentInfo(filename=sanitize(filename)[:200], mime_type=mime,
                                   size=int(body.get("size", 0) or 0)))
    elif mime == "text/plain":
        plain.append(decode_b64url(body.get("data", "")))
    elif mime == "text/html":
        html.append(decode_b64url(body.get("data", "")))

    for child in part.get("parts", []) or []:
        _walk(child, plain, html, atts)


def extract_body(payload: dict, max_chars: int = 8000,
                 strip_quotes: bool = True) -> tuple[str, tuple[AttachmentInfo, ...], bool]:
    """Return (body_text, attachments, truncated). Prefers text/plain, falls back to HTML."""
    plain: list[str] = []
    html: list[str] = []
    atts: list[AttachmentInfo] = []
    _walk(payload or {}, plain, html, atts)

    text = "\n".join(p for p in plain if p.strip())
    if not text.strip():
        text = html_to_text("\n".join(html))
    text = sanitize(text)
    if strip_quotes:
        text = sanitize(strip_quoted(text))

    truncated = len(text) > max_chars
    if truncated:
        text = text[:max_chars].rstrip()
    return text, tuple(atts), truncated
