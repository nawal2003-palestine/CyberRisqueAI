"""Split page texts into chunks that fit the LLM context window.

Each chunk keeps its page range, and page markers ("[Page N]") are inserted in
the text so that the LLM can report the page number of every quote.
"""
from __future__ import annotations

from dataclasses import dataclass


def estimate_tokens(text: str) -> int:
    """Rough estimate: ~4 characters per token for English text."""
    return max(1, len(text) // 4)


@dataclass
class TextChunk:
    index: int
    page_start: int
    page_end: int
    text: str

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)


def _split_long_page(number: int, text: str, max_chars: int) -> list[tuple[int, str]]:
    parts, current = [], ""
    for para in text.split("\n"):
        if len(current) + len(para) + 1 > max_chars and current:
            parts.append((number, current))
            current = ""
        while len(para) > max_chars:                 # very long paragraph
            parts.append((number, para[:max_chars]))
            para = para[max_chars:]
        current = f"{current}\n{para}" if current else para
    if current:
        parts.append((number, current))
    return parts


def chunk_pages(pages: list[tuple[int, str]], max_tokens: int = 2000, overlap_tokens: int = 150) -> list[TextChunk]:
    """pages: list of (page_number, text)."""
    max_chars, overlap_chars = max_tokens * 4, overlap_tokens * 4
    units: list[tuple[int, str]] = []
    for number, text in pages:
        if not text.strip():
            continue
        units.extend(_split_long_page(number, text, max_chars - 50))

    chunks: list[TextChunk] = []
    buf: list[tuple[int, str]] = []
    size = 0
    has_new = False

    def flush():
        nonlocal buf, size, has_new
        if not buf:
            return
        body, last_page = [], None
        for number, text in buf:
            if number != last_page:
                body.append(f"[Page {number}]")
                last_page = number
            body.append(text)
        chunks.append(TextChunk(len(chunks), buf[0][0], buf[-1][0], "\n".join(body)))
        # overlap: keep the end of the last unit
        tail_page, tail_text = buf[-1]
        tail = tail_text[-overlap_chars:] if overlap_chars else ""
        buf = [(tail_page, tail)] if tail else []
        size = len(tail)
        has_new = False

    for number, text in units:
        if size + len(text) > max_chars and size > 0:
            flush()
        buf.append((number, text))
        size += len(text)
        has_new = True
    if has_new:
        flush()
    return chunks
