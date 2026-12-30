"""Quick check of an uploaded document, before any AI analysis.

Tells the analyst whether the platform can read the document (text, scanned pages, OCR),
how many sentences it contains, its language, whether it contains a prompt injection, and
how long the analysis is expected to take on the current computer."""
from __future__ import annotations

import re

from app.ingestion.parser import DocumentError, parse_document
from app.ingestion.sentences import is_injection, split_sentences

_EN = {"the", "and", "of", "to", "is", "are", "with", "for", "has", "on", "not"}
_FR = {"le", "la", "les", "et", "des", "est", "sont", "pour", "avec", "une", "pas", "du", "dans"}


def ocr_available() -> bool:
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def guess_language(text: str) -> str:
    words = re.findall(r"[a-zàâçéèêëîïôûùüÿ]+", text.lower())
    en = sum(w in _EN for w in words); fr = sum(w in _FR for w in words)
    if not words or max(en, fr) < 5:
        return "unknown"
    return "French" if fr > en else "English"


def estimate_minutes(n_sentences: int, sentences_per_call: int = 24) -> int:
    """Rough duration on a laptop CPU with a 3B model, from the measured runs (about 1 hour for
    a 3-page document of 47 sentences)."""
    calls = max(1, -(-n_sentences // sentences_per_call))
    return int(round(25 + calls * 8 + n_sentences * 0.15))


def check_document(data: bytes, filename: str, ocr_lang: str, sentences_per_call: int = 24) -> dict:
    warnings: list[str] = []
    try:
        doc = parse_document(data, filename, ocr_lang)
    except DocumentError as exc:
        hint = "" if ocr_available() else (" The document is probably scanned and OCR (Tesseract) is not installed "
                                            "on this computer.")
        return {"readable": False, "error": str(exc) + hint, "warnings": []}
    sentences = split_sentences([(p.number, p.text) for p in doc.pages])
    injections = [s.text for s in sentences if is_injection(s.text)]
    empty_pages = [p.number for p in doc.pages if len(p.text.strip()) < 40]
    if empty_pages:
        warnings.append(f"Pages without readable text: {empty_pages[:10]}" +
                        ("" if ocr_available() else " (scanned pages need OCR, which is not installed)"))
    if doc.ocr_pages:
        warnings.append(f"{doc.ocr_pages} page(s) read by OCR: check the extracted facts carefully.")
    if injections:
        warnings.append(f"{len(injections)} sentence(s) give instructions to AI tools: they will be removed "
                        "before the analysis.")
    if len(sentences) < 10:
        warnings.append("Very little text: the analysis will find few facts.")
    if len(sentences) > 400:
        warnings.append("Long document: the analysis may take several hours on a computer without GPU.")
    lang = guess_language(" ".join(p.text for p in doc.pages))
    return {"readable": True, "filename": filename, "pages": len(doc.pages), "ocr_pages": doc.ocr_pages,
            "characters": doc.total_chars, "sentences": len(sentences) - len(injections),
            "prompt_injections": len(injections), "language": lang,
            "estimated_minutes": estimate_minutes(len(sentences), sentences_per_call), "warnings": warnings}
