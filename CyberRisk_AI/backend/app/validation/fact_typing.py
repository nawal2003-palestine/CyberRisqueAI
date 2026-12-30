"""Deterministic correction of fact types proposed by the LLM.

Small local models often label a weakness as an asset ("No multi-factor
authentication implemented" -> asset) or a past incident as a threat. These
rules fix the most frequent confusions so that the asset inventory only
contains real assets and existing controls are recognised. Every change is
reported so that it can be logged and reviewed by the analyst.
"""
from __future__ import annotations

import re

WEAKNESS_PATTERNS = [
    r"\bno\b", r"\bnot\b", r"\bnever\b", r"\bwithout\b", r"\black(s|ing)? of\b", r"\bmissing\b",
    r"\bmanual(ly)?\b", r"\bshare[sd]? the same\b", r"\bshared (admin|administrator|account)", r"\bflat\b",
    r"\boutdated\b", r"\bobsolete\b", r"\bunsupported\b", r"\bend[- ]of[- ](life|support)\b", r"\bweak\b",
    r"\bnever expire", r"\b2012 r2\b", r"\bwindows (xp|7|server 2008)\b", r"\bunpatched\b", r"\buntested\b",
    r"\binsufficient\b", r"\blimited\b",
    # French (descriptions copied from a French document)
    r"\bpas de\b", r"\baucun(e)?\b", r"\bn'(est|a|ont|sont) pas\b", r"\bne .{1,30} pas\b", r"\bjamais\b",
    r"\bsans\b", r"\bmanuel(le)?(ment)?\b", r"\bobsol[eè]te\b", r"\bnon (chiffr|test|mis|prot|document)",
    r"\bpartag[ée]s? (le m[eê]me|un m[eê]me)\b", r"\binsuffisant", r"\bfaible\b",
]
CONTROL_PATTERNS = [
    r"firewall", r"anti-?virus", r"anti-?malware", r"\bedr\b", r"backup", r"backed up", r"\bpolicy\b", r"password (rule|policy)",
    r"passwords must", r"\bmfa\b", r"multi-factor", r"encrypt", r"\bvpn\b", r"logging", r"\blogs?\b", r"monitoring",
    r"patch", r"awareness", r"access control",
    r"pare-?feu", r"sauvegard", r"politique", r"chiffr", r"journalisation", r"journaux", r"sensibilisation",
    r"mots? de passe doi", r"contr[oô]le d'acc[eè]s",
]
# Security devices are both an asset (they must be protected) and a control.
DEVICE_CONTROLS = [r"firewall", r"\bvpn\b", r"proxy", r"gateway", r"pare-?feu", r"passerelle"]
DATE = re.compile(r"\b(19|20)\d{2}\b|\b(january|february|march|april|may|june|july|august|september|october|"
                  r"november|december|janvier|f[eé]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|"
                  r"novembre|d[eé]cembre)\b|\blast (year|month|week)\b|\bago\b|\bil y a\b", re.I)

_W = re.compile("|".join(WEAKNESS_PATTERNS), re.I)
_C = re.compile("|".join(CONTROL_PATTERNS), re.I)
_D = re.compile("|".join(DEVICE_CONTROLS), re.I)


def looks_like_weakness(text: str) -> bool:
    return bool(_W.search(text or ""))


def looks_like_control(text: str) -> bool:
    return bool(_C.search(text or ""))


def is_heading(quote: str) -> bool:
    q = (quote or "").strip()
    return bool(q) and len(q.split()) <= 4 and not re.search(r"[.!?]$", q)


def correct_type(ftype: str, description: str, quote: str) -> tuple[str, str]:
    """Return (new_type, reason). reason is '' when the type is kept."""
    desc = description or ""
    if ftype != "context" and is_heading(quote):
        return "context", "section heading, not a fact"
    if ftype == "asset":
        if looks_like_weakness(desc):
            return "weakness", "asset described as a missing or weak measure"
        if looks_like_control(desc) and not _D.search(desc):
            return "control", "asset described as a security measure"
    if ftype == "threat" and DATE.search(quote or ""):
        return "incident", "dated past event"
    if ftype == "control" and looks_like_weakness(desc) and not looks_like_control(desc):
        return "weakness", "control described as missing"
    return ftype, ""


def org_name_from_title(first_page_text: str) -> str:
    """Fallback organisation name: the document title before a separator, e.g.
    'Atlas MicroFinance - Information System Case Study' -> 'Atlas MicroFinance'."""
    for line in (first_page_text or "").split("\n"):
        line = line.strip()
        if len(line.split()) < 2:
            continue
        m = re.match(r"^(?:case study|[ée]tude de cas)\s*[:\-–]\s*(.+)$", line, re.I)
        if m and len(m.group(1).split()) <= 6:
            return m.group(1).strip()
        m = re.match(r"^(.+?)\s+[\-–—:|]\s+.+$", line)
        name = (m.group(1) if m else "").strip()
        if name and len(name.split()) <= 6 and not re.search(r"case study|report|assessment|[ée]tude|rapport", name, re.I):
            return name
        break
    # "Veyrane Industrie est une entreprise ..." / "Atlas MicroFinance is a ..."
    m = re.search(r"(?:^|[.\n]\s*)((?:[A-Z][\w&'-]+)(?:\s+[A-Z][\w&'-]+){0,3})\s+(?:est\s+une?|is\s+an?)\s",
                  first_page_text or "")
    if m and not re.search(r"^(?:Le|La|Les|L|The|This|Ce|Cette|Il|Elle)$", m.group(1).split()[0]):
        return m.group(1).strip()
    return ""


def size_from_text(text: str) -> str:
    m = re.search(r"\b(employs|employing|has|with)\s+(about |approximately |around |over )?([\d,. ]{1,7})\s+"
                  r"(people|employees|staff|persons)", text or "", re.I)
    if m:
        return f"{m.group(3).strip()} employees"
    m = re.search(r"\b(emploie|compte|regroupe|avec)\s+(environ |pr[eè]s de |plus de )?([\d  .]{1,7})\s+"
                  r"(personnes|salari[ée]s|employ[ée]s|collaborateurs|agents)", text or "", re.I)
    return f"{m.group(3).strip()} employees" if m else ""


# ---------------------------------------------------------------- asset names and categories
_LEAD = re.compile(r"^(?:the |a |an |our |all |le |la |les |l'|un |une |des )", re.I)
_CUT = re.compile(r",| which | that | where | used by | used for | including | located | for checking | allows? "
                  r"| containing | protected by | backed up | qui | dont | utilis[ée]e?s? | contenant | prot[ée]g[ée]e? par"
                  r"| h[ée]berg[ée]e? sur ", re.I)


def short_asset_name(text: str, max_len: int = 60) -> str:
    """'SRV-01 hosts the core banking application (LoanCore) and its SQL database, which ...'
    -> 'SRV-01 - core banking application (LoanCore)'. Short names are kept unchanged."""
    t = re.sub(r"\s+", " ", (text or "").strip()).rstrip(".")
    if len(t) <= 45:
        return t
    m = re.match(r"^([A-Z]{2,}[-_ ]?\d+[A-Z]?)\s+(?:hosts|is|runs|stores|provides|contains|h[ée]berge|est|ex[ée]cute|contient|fournit)\s+(.+)$", t)
    if m:
        rest = re.sub(r"^(?:le |la |les |l'|un |une |des )", "", _LEAD.sub("", m.group(2)), flags=re.I)
        rest = re.split(r" and its | and also |,| which | where | used by | including | et sa | et son | et ses "
                        r"| qui | dont | utilis", rest)[0]
        out = f"{m.group(1)} - {rest}"
        return out if len(out) <= max_len else out[:max_len].rsplit(" ", 1)[0]
    m = re.match(r"^(?:the )?[a-z ]{3,30} hosts (.+)$", t, re.I)
    if m:
        t = m.group(1)
    m = re.match(r"^(?:employees|users|staff|customers) use (?:about |around |approximately )?(?:\d+ )?(.+)$", t, re.I)
    if m:
        t = m.group(1)
    t = _LEAD.sub("", t)
    t = _CUT.split(t)[0].strip()
    if len(t) > max_len:
        t = t[:max_len].rsplit(" ", 1)[0]
    return t[:1].upper() + t[1:]


CATEGORY_RULES = [
    ("Network", r"network|firewall|vpn|wi-?fi|router|switch|internet connection|r[ée]seau|pare-?feu|routeur"),
    ("Data", r"database|backup|backed up|\bdata\b|records|documents|nas\b|base de donn|sauvegard|donn[ée]es|dossiers"),
    ("Software", r"application|portal|software|erp|crm|payroll|logiciel|portail|paie"),
    ("Service", r"e-?mail|exchange|active directory|domain controller|dns|dhcp|service|messagerie|cloud|saas"),
    ("Hardware", r"server|workstation|laptop|computer|device|printer|room|serveur|poste|ordinateur|portable|"
                 r"imprimante|salle|smartphone|t[ée]l[ée]phone"),
    ("People", r"employee|staff|administrator|user|team|employ[ée]|personnel|utilisateur|[ée]quipe"),
]


def guess_category(name: str, allowed: list[str]) -> str:
    for cat, pattern in CATEGORY_RULES:
        if cat in allowed and re.search(pattern, name or "", re.I):
            return cat
    return ""


def clean_vulnerability(text: str) -> str:
    return re.sub(r"^\s*(?:weakness|fact|f)\s*(?:id)?\s*[:#]?\s*\d+\s*[-:–]\s*", "", text or "", flags=re.I).strip()


_STOP = {"information", "about", "their", "there", "which", "other", "these", "those", "known", "unknown",
         "number", "whether", "status", "details", "organisation", "organization", "company", "including"}


def gap_is_answered(gap: str, fact_texts: list[str]) -> bool:
    """An information gap is answered when most of its significant words appear in one fact."""
    words = {w for w in re.findall(r"[a-z]{5,}", (gap or "").lower()) if w not in _STOP}
    if len(words) < 2:
        return False
    best = max((sum(1 for w in words if w in t) for t in fact_texts), default=0)
    return best / len(words) >= 0.6
