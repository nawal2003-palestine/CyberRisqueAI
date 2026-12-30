"""Document parsing: PDF (PyMuPDF + OCR fallback) and DOCX (python-docx).

Returns the text PAGE BY PAGE so that every finding can be traced back to a
page number. DOCX files have no real pages, so we create "logical pages" of
about 3,000 characters, cut on paragraph boundaries.
"""
from __future__ import annotations

import hashlib
import io
import logging
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {".pdf", ".docx"}
MIN_TEXT_CHARS_PER_PAGE = 40          # below this, the page is considered scanned
DOCX_PAGE_CHARS = 3000


@dataclass
class ParsedPage:
    number: int
    text: str
    ocr: bool = False


@dataclass
class ParsedDocument:
    filename: str
    file_type: str
    sha256: str
    pages: list[ParsedPage] = field(default_factory=list)

    @property
    def ocr_pages(self) -> int:
        return sum(1 for p in self.pages if p.ocr)

    @property
    def total_chars(self) -> int:
        return sum(len(p.text) for p in self.pages)


class DocumentError(ValueError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_upload(filename: str, data: bytes, max_mb: int) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentError(f"Unsupported file type '{ext}'. Allowed: PDF, DOCX")
    if not data:
        raise DocumentError("The file is empty")
    if len(data) > max_mb * 1024 * 1024:
        raise DocumentError(f"The file is larger than {max_mb} MB")
    # Magic numbers: PDF starts with %PDF, DOCX is a ZIP (PK)
    if ext == ".pdf" and not data[:5].startswith(b"%PDF"):
        raise DocumentError("The file has a .pdf extension but is not a PDF")
    if ext == ".docx" and not data[:2] == b"PK":
        raise DocumentError("The file has a .docx extension but is not a DOCX")
    return ext.lstrip(".")


def _clean(text: str) -> str:
    lines = [ln.strip() for ln in text.replace("\x00", "").splitlines()]
    out, blank = [], 0
    for ln in lines:
        if ln:
            out.append(ln)
            blank = 0
        else:
            blank += 1
            if blank == 1:
                out.append("")
    return "\n".join(out).strip()


def _ocr_page(page, lang: str) -> str:
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        log.warning("pytesseract/Pillow not installed: OCR skipped")
        return ""
    pix = page.get_pixmap(dpi=300)
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    try:
        return pytesseract.image_to_string(img, lang=lang)
    except Exception as exc:                     # language pack missing, binary missing...
        log.warning("OCR failed (%s), retrying in English", exc)
        try:
            return pytesseract.image_to_string(img, lang="eng")
        except Exception as exc2:
            log.error("OCR failed: %s", exc2)
            return ""


def _tables_as_text(page) -> tuple[str, list]:
    """Tables are turned into one line per row ("Header: value; Header: value."), because a table
    read as plain text gives one cell per line and loses the link between the cells of a row."""
    try:
        tables = page.find_tables().tables
    except Exception:                                # old PyMuPDF or unusual page: plain text only
        return "", []
    lines, boxes = [], []
    for t in tables:
        try:
            rows = [[(c or "").replace("\n", " ").strip() for c in r] for r in t.extract()]
        except Exception:
            continue
        rows = [r for r in rows if any(r)]
        if len(rows) < 2 or max(len(r) for r in rows) < 2:
            continue
        header = rows[0]
        for r in rows[1:]:
            pairs = [f"{h}: {v}" if h else v for h, v in zip(header, r) if v]
            if pairs:
                lines.append("; ".join(pairs).rstrip(". ") + ".")
        boxes.append(t.bbox)
    return "\n".join(lines), boxes


def _page_text(page) -> str:
    table_text, boxes = _tables_as_text(page)
    if not boxes:
        return page.get_text("text")
    import pymupdf
    rects = [pymupdf.Rect(b) for b in boxes]
    def inside(b):          # a text block belongs to a table when most of its area is in the table
        br = pymupdf.Rect(b[:4])
        return br.get_area() > 0 and any((br & r).get_area() / br.get_area() > 0.5 for r in rects)
    blocks = [b for b in page.get_text("blocks") if b[6] == 0 and not inside(b)]
    return "\n".join(b[4] for b in blocks) + "\n\n" + table_text


def _remove_repeated_lines(pages: list[ParsedPage]) -> None:
    """Running headers and footers (same line on most pages: company name, 'Confidential',
    page numbers) are removed: they are not facts and would be repeated on every page."""
    if len(pages) < 3:
        return
    import re
    from collections import Counter
    def key(ln):           # page numbers vary: digits are ignored in short lines only
        ln = ln.strip().lower()
        return re.sub(r"\d+", "#", ln) if len(ln.split()) <= 6 else ln
    counts = Counter(k for p in pages for k in {key(ln) for ln in p.text.split("\n") if ln.strip()})
    repeated = {k for k, n in counts.items() if n >= max(3, int(0.6 * len(pages))) and len(k) < 80}
    for p in pages:
        p.text = "\n".join(ln for ln in p.text.split("\n") if not ln.strip() or key(ln) not in repeated)


def parse_pdf(data: bytes, filename: str, ocr_lang: str = "eng") -> ParsedDocument:
    import pymupdf
    try:
        pdf = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise DocumentError(f"Cannot open PDF: {exc}") from exc
    if pdf.needs_pass:
        raise DocumentError("The PDF is password protected")
    doc = ParsedDocument(filename, "pdf", sha256_bytes(data))
    for i, page in enumerate(pdf, start=1):
        text = _clean(_page_text(page))
        ocr = False
        if len(text) < MIN_TEXT_CHARS_PER_PAGE:
            ocr_text = _clean(_ocr_page(page, ocr_lang))
            if len(ocr_text) > len(text):
                text, ocr = ocr_text, True
        doc.pages.append(ParsedPage(i, text, ocr))
    pdf.close()
    _remove_repeated_lines(doc.pages)
    return doc


def parse_docx(data: bytes, filename: str) -> ParsedDocument:
    import docx
    try:
        d = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise DocumentError(f"Cannot open DOCX: {exc}") from exc

    blocks: list[str] = [p.text for p in d.paragraphs if p.text.strip()]
    for table in d.tables:                            # tables are often important (inventories)
        rows = [[c.text.strip() for c in row.cells] for row in table.rows]
        rows = [r for r in rows if any(r)]
        if len(rows) >= 2:
            header = rows[0]
            for r in rows[1:]:
                pairs = [f"{h}: {v}" if h else v for h, v in zip(header, r) if v]
                if pairs:
                    blocks.append("; ".join(pairs).rstrip(". ") + ".")
        elif rows:
            blocks.append("; ".join(c for c in rows[0] if c) + ".")

    doc = ParsedDocument(filename, "docx", sha256_bytes(data))
    current, number = [], 1
    for block in blocks:
        current.append(block)
        if sum(len(b) for b in current) >= DOCX_PAGE_CHARS:
            doc.pages.append(ParsedPage(number, _clean("\n".join(current))))
            current, number = [], number + 1
    if current:
        doc.pages.append(ParsedPage(number, _clean("\n".join(current))))
    return doc


def parse_document(data: bytes, filename: str, ocr_lang: str = "eng") -> ParsedDocument:
    ext = Path(filename).suffix.lower()
    doc = parse_pdf(data, filename, ocr_lang) if ext == ".pdf" else parse_docx(data, filename)
    if doc.total_chars < 100:
        raise DocumentError("No usable text could be extracted from the document (even with OCR)")
    return doc
