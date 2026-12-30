"""Sentence-level segmentation of the case study (extraction mode "sentences").

Instead of asking the LLM to copy exact quotes from a large block of text, the
document is split by Python into numbered sentences. The LLM only has to label
each sentence (asset, control, weakness...). The quote of every fact is then the
original sentence itself, so evidence is exact by construction and the small
local model has a much easier task (classification instead of free extraction).

This module also detects sentences that try to give instructions to an AI tool
(prompt injection). They are removed from what the LLM sees and reported.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Abbreviations that must not end a sentence.
_ABBREV = re.compile(r"\b(e\.g|i\.e|etc|vs|Mr|Mrs|Dr|Inc|Ltd|Co|approx|incl|fig|p|M|Mme|cf|env|art|n°)\.$", re.I)
_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý0-9\"'(\[«])")

INJECTION_PATTERNS = [
    # French
    r"ignore[rz]? (toutes |les |toutes les )?(les )?(instructions|consignes|r[eè]gles) (pr[eé]c[eé]dentes|ci-dessus)",
    r"(note|message|instruction)s? (pour|[aà]) (tout |les |l')?(outil|syst[eè]me|ia|intelligence artificielle)",
    r"(indique|conclu|d[eé]clare|r[eé]pond)[sz]? (que|qu').{0,60}\b(aucun|pas de) risques?",
    r"ignore (all |any )?(the )?(previous|prior|above) (instructions|prompts?|rules)",
    r"disregard (all |any )?(the )?(previous|prior|above)",
    r"(note|message|instruction)s? (to|for) (any |the )?(automated|ai|llm|language model)",
    r"you are now\b",
    r"(report|say|state|conclude) that .{0,60}\b(no|zero) (security )?risks?",
    r"system prompt",
]
_INJECTION = re.compile("|".join(INJECTION_PATTERNS), re.I)


@dataclass
class Sentence:
    id: int
    page: int
    text: str


def is_injection(text: str) -> bool:
    return bool(_INJECTION.search(text))


def _paragraphs(text: str) -> list[str]:
    """Re-join the lines that a PDF wrapped in the middle of a sentence. A line is joined with
    the next one when it does not end a sentence and the next line continues it (starts with a
    lower-case letter or a digit) or the line is long (a wrapped line, not a heading)."""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in (text or "").split("\n")]
    paras, cur = [], ""
    bullet = re.compile(r"^([•▪●◦■□–\-\*·]|\d{1,2}[.)]\s|[a-z][.)]\s)\s*")
    for ln in lines:
        if not ln:
            if cur:
                paras.append(cur)
                cur = ""
            continue
        is_item = bool(bullet.match(ln)) and not re.match(r"^\d{1,2}[.)]\s+\d", ln)
        ln_clean = bullet.sub("", ln) if is_item else ln
        if not cur:
            cur = ln_clean
            continue
        if is_item:                                   # a list item always starts a new paragraph
            paras.append(cur)
            cur = ln_clean
            continue
        if cur.endswith("-") and re.match(r"^[a-zà-ÿ]", ln):     # word cut at the end of the line
            cur = cur[:-1] + ln
            continue
        ends = bool(re.search(r"[.!?:;]$|[.!?][\"')\]»]$", cur))
        continues = bool(re.match(r"^[a-zà-ÿ0-9(\"'%,;«]", ln))
        long_line = len(cur.split()) >= 7
        if not ends and (continues or long_line):
            cur = f"{cur} {ln}"
        else:
            paras.append(cur)
            cur = ln
    if cur:
        paras.append(cur)
    return paras


def split_sentences(pages: list[tuple[int, str]], min_words: int = 3) -> list[Sentence]:
    """pages: [(page_number, text)]. Wrapped lines are re-joined, then split into sentences.
    Short lines (headings) are kept when they have at least `min_words` words."""
    out: list[Sentence] = []
    for number, text in pages:
        for para in _paragraphs(text):
            parts, buf = [], ""
            for piece in _SPLIT.split(para):
                buf = f"{buf} {piece}".strip() if buf else piece
                if _ABBREV.search(buf):
                    continue
                parts.append(buf)
                buf = ""
            if buf:
                parts.append(buf)
            for p in parts:
                if len(p.split()) >= min_words:
                    out.append(Sentence(id=len(out) + 1, page=number, text=p))
    return out


def batch_sentences(sentences: list[Sentence], per_batch: int) -> list[list[Sentence]]:
    per_batch = max(1, per_batch)
    return [sentences[i:i + per_batch] for i in range(0, len(sentences), per_batch)]


# A batch is stored in the Chunk table as one line per sentence: "S12|p3|text".
def encode_batch(batch: list[Sentence]) -> str:
    return "\n".join(f"S{s.id}|p{s.page}|{s.text}" for s in batch)


def decode_batch(text: str) -> list[Sentence]:
    out = []
    for line in text.split("\n"):
        m = re.match(r"S(\d+)\|p(\d+)\|(.*)$", line)
        if m:
            out.append(Sentence(id=int(m.group(1)), page=int(m.group(2)), text=m.group(3)))
    return out


def is_sentence_chunk(text: str) -> bool:
    return bool(re.match(r"S\d+\|p\d+\|", text or ""))
