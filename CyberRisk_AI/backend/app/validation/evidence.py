"""Evidence verification: does the quote returned by the LLM really exist in
the source document? This is our main protection against hallucinations."""
from __future__ import annotations

import re
import unicodedata

from rapidfuzz import fuzz


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = text.replace("’", "'").replace("“", '"').replace("”", '"').replace("–", "-").replace("—", "-")
    text = re.sub(r"\[page \d+\]", " ", text)
    text = re.sub(r"[^\w%'\-\.]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def quote_score(quote: str, source: str) -> float:
    """0-100 similarity between the quote and the best matching part of the source."""
    q, s = normalize(quote), normalize(source)
    if len(q) < 12:                    # too short to be meaningful evidence
        return 0.0
    if q in s:
        return 100.0
    return float(fuzz.partial_ratio(q, s))


def verify_quote(quote: str, pages: dict[int, str], claimed_page: int, threshold: int = 85) -> tuple[bool, float, int]:
    """Check the claimed page first, then neighbours, then the whole document.

    Returns (valid, score, page_where_found).
    """
    order = [claimed_page, claimed_page - 1, claimed_page + 1]
    order += [p for p in sorted(pages) if p not in order]
    best_score, best_page = 0.0, claimed_page
    for p in order:
        if p not in pages:
            continue
        score = quote_score(quote, pages[p])
        if score > best_score:
            best_score, best_page = score, p
        if score >= 99:
            break
    return best_score >= threshold, round(best_score, 1), best_page
