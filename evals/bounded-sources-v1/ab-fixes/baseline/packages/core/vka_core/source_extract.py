"""Offline extraction of untrusted bytes; call inside a supervised process.

pypdf is a parser, not a sandbox. In particular, compressed PDF streams can use
substantial CPU and memory before text limits are checked. The parent must enforce
wall time, RSS and cancellation. This module never opens source paths or URLs.
"""

import io
import unicodedata
from html.parser import HTMLParser

MAX_INPUT_BYTES = 20 * 1024 * 1024
MAX_TEXT_BYTES = 65536
MAX_PAGES = 200
MAX_TITLE_CHARS = 200
PARSER_VERSION = "vka-source-v1/pypdf-6.21.4"
MEDIA_TYPES = ("text/plain", "text/markdown", "text/html", "application/pdf")
ERROR_CODES = frozenset(
    {
        "invalid_source",
        "unsupported_media",
        "no_text",
        "encrypted_pdf",
        "page_limit",
        "content_limit",
        "parse_failed",
    }
)


class SourceExtractionError(ValueError):
    """Only a static error code may cross the extraction boundary."""

    def __init__(self, code: str):
        self.code = code if isinstance(code, str) and code in ERROR_CODES else "parse_failed"
        super().__init__(self.code)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    if any(unicodedata.category(c) in {"Cc", "Cs"} and c not in "\n\t" for c in text):
        raise SourceExtractionError("invalid_source")
    return text


def _body(text: str) -> str:
    text = _normalize(text)
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise SourceExtractionError("content_limit")
    if not text.strip():
        raise SourceExtractionError("no_text")
    return text


def _title(text: str) -> str:
    # Display-only metadata is the sole field that may be truncated.
    return " ".join(_normalize(text).split())[:MAX_TITLE_CHARS]


_HIDDEN = frozenset({"script", "style", "noscript", "template", "iframe", "object", "svg"})
_BLOCKS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tr",
        "ul",
    }
)


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self.hidden: list[str] = []
        self.in_head = False
        self.in_title = False

    def _newline(self):
        if self.parts and not self.parts[-1].endswith("\n"):
            self.parts.append("\n")

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            # Raw-text script/style contents are handled by HTMLParser itself.
            if tag in _HIDDEN:
                self.hidden.append(tag)
            return
        if tag in _HIDDEN:
            self.hidden.append(tag)
            return
        if tag == "head":
            self.in_head = True
        elif tag == "title":
            self.in_title = True
        elif tag == "body":
            # Recover a common malformed document with an unclosed head.
            self.in_head = self.in_title = False
        elif not self.in_head and not self.in_title:
            if tag in _BLOCKS:
                self._newline()
            elif tag in {"td", "th"} and self.parts:
                self.parts.append("\t")

    def handle_endtag(self, tag):
        if self.hidden:
            if tag in self.hidden:
                # A malformed nested tag must not keep all later body hidden.
                index = len(self.hidden) - 1 - self.hidden[::-1].index(tag)
                del self.hidden[index:]
            return
        if tag == "head":
            self.in_head = self.in_title = False
        elif tag == "title":
            self.in_title = False
        elif not self.in_head and not self.in_title and tag in _BLOCKS:
            self._newline()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        if self.hidden:
            return
        if self.in_title:
            self.title_parts.append(data)
        elif not self.in_head:
            # Preserve source whitespace and preformatted line breaks. No markup,
            # URL or instruction is executed.
            self.parts.append(data)


def _extract_html(text: str) -> tuple[str, str]:
    parser = _HTMLText()
    parser.feed(text)
    parser.close()
    return _body("".join(parser.parts).strip()), _title("".join(parser.title_parts))


def _reject_active_pdf(reader):
    """Reject active catalog features; never enumerate/extract attachments.

    Ordinary link annotations are inert: we do not resolve or follow them.
    Page-level active features are checked separately before extracting text.
    """
    root = reader.trailer["/Root"]
    if any(key in root for key in ("/OpenAction", "/AA", "/AF")):
        raise SourceExtractionError("invalid_source")
    names = root.get("/Names")
    if names is not None:
        names = names.get_object()
        if any(key in names for key in ("/EmbeddedFiles", "/JavaScript")):
            raise SourceExtractionError("invalid_source")


def _reject_active_page(page):
    if any(key in page for key in ("/AA", "/AF")):
        raise SourceExtractionError("invalid_source")
    annotations = page.get("/Annots")
    if annotations is None:
        return
    for reference in annotations.get_object():
        annotation = reference.get_object()
        if annotation.get("/Subtype") == "/FileAttachment" or any(
            key in annotation for key in ("/AA", "/AF", "/FS")
        ):
            raise SourceExtractionError("invalid_source")
        action = annotation.get("/A")
        if action is not None:
            action = action.get_object()
            # Retain ordinary inert hyperlinks/internal destinations. All other
            # action types and chained actions are conservatively refused.
            if action.get("/S") not in {"/URI", "/GoTo"} or "/Next" in action:
                raise SourceExtractionError("invalid_source")


def _extract_pdf(raw: bytes) -> tuple[str, str, int]:
    # Lazy import keeps the plain-text path independent of PDF initialization.
    from pypdf import PdfReader

    if not raw.startswith(b"%PDF-"):
        raise SourceExtractionError("invalid_source")
    reader = PdfReader(io.BytesIO(raw), strict=True)
    # Even an empty password must not silently permit an encrypted document.
    if reader.is_encrypted:
        raise SourceExtractionError("encrypted_pdf")
    _reject_active_pdf(reader)
    count = len(reader.pages)
    if count > MAX_PAGES:
        raise SourceExtractionError("page_limit")
    parts: list[str] = []
    size = 0
    has_text = False
    for number, page in enumerate(reader.pages, 1):
        _reject_active_page(page)
        text = _normalize(page.extract_text() or "")
        has_text = has_text or bool(text.strip())
        # Stable visible separators preserve page positions, including blank pages.
        part = f"--- Page {number} ---\n{text}"
        size += len(part.encode("utf-8")) + (2 if parts else 0)
        if size > MAX_TEXT_BYTES:
            raise SourceExtractionError("content_limit")
        parts.append(part)
    if not has_text:
        raise SourceExtractionError("no_text")
    metadata = reader.metadata
    title = metadata.get("/Title", "") if metadata else ""
    return _body("\n\n".join(parts)), _title(title if isinstance(title, str) else ""), count


def extract_source(raw: bytes, media_type: str) -> dict:
    """Return exactly the frozen A fields, or raise a static-code error.

    Non-PDF page_count is None. Missing titles are empty strings. PDF body text
    uses ``--- Page N ---`` followed by LF for every page, joined by two LFs.
    Only UTF-8 (with optional initial BOM) is accepted for text, including HTML.
    Body limits apply after NFC/LF normalization and include page separators.
    """
    if not isinstance(raw, bytes) or not isinstance(media_type, str):
        raise SourceExtractionError("invalid_source")
    if media_type not in MEDIA_TYPES:
        raise SourceExtractionError("unsupported_media")
    if len(raw) > MAX_INPUT_BYTES:
        raise SourceExtractionError("content_limit")
    if not raw:
        raise SourceExtractionError("no_text")
    try:
        title = ""
        page_count = None
        if media_type == "application/pdf":
            text, title, page_count = _extract_pdf(raw)
        else:
            try:
                decoded = raw.decode("utf-8-sig", errors="strict")
            except UnicodeDecodeError:
                raise SourceExtractionError("invalid_source") from None
            if media_type == "text/html":
                text, title = _extract_html(decoded)
            else:
                text = _body(decoded)
        return {
            "text": text,
            "title": title,
            "page_count": page_count,
            "media_type": media_type,
            "parser_version": PARSER_VERSION,
        }
    except SourceExtractionError:
        raise
    except Exception:
        raise SourceExtractionError("parse_failed") from None
