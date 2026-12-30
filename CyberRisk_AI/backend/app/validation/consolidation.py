"""Consolidation: merge duplicate facts coming from different chunks and build
a single asset inventory. Fully deterministic (fuzzy string matching)."""
from __future__ import annotations

import re

from rapidfuzz import fuzz

from app.validation.evidence import normalize

STOPWORDS = {"the", "a", "an", "of", "for", "and", "company", "s", "its", "our"}


def _key(name: str) -> str:
    words = [w for w in normalize(name).split() if w not in STOPWORDS]
    return " ".join(words)


def same_asset(a: str, b: str, threshold: int = 85) -> bool:
    ka, kb = _key(a), _key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    return fuzz.token_set_ratio(ka, kb) >= threshold and fuzz.ratio(ka, kb) >= 60


def same_fact(a: dict, b: dict, threshold: int = 90) -> bool:
    if a["type"] != b["type"]:
        return False
    if normalize(a["quote"]) == normalize(b["quote"]):
        return True
    return fuzz.token_set_ratio(normalize(a["description"]), normalize(b["description"])) >= threshold


def deduplicate(facts: list[dict]) -> dict[int, int]:
    """facts: dicts with id, type, description, quote. Returns {duplicate_id: kept_id}."""
    kept: list[dict] = []
    duplicates: dict[int, int] = {}
    for f in facts:
        match = next((k for k in kept if same_fact(f, k)), None)
        if match:
            duplicates[f["id"]] = match["id"]
        else:
            kept.append(f)
    return duplicates


def build_inventory(asset_facts: list[dict]) -> list[dict]:
    """asset_facts: dicts with id, description, related_asset, asset_category.
    Returns [{"code","name","category","fact_ids"}]."""
    groups: list[dict] = []
    for f in asset_facts:
        name = (f.get("related_asset") or f["description"]).strip()
        name = re.sub(r"\s+", " ", name)[:120]
        group = next((g for g in groups if same_asset(g["name"], name)), None)
        if group:
            group["fact_ids"].append(f["id"])
            if not group["category"] and f.get("asset_category"):
                group["category"] = f["asset_category"]
        else:
            groups.append({"name": name, "category": f.get("asset_category") or "", "fact_ids": [f["id"]]})
    for i, g in enumerate(groups, start=1):
        g["code"] = f"A{i:02d}"
    return groups


def match_asset(name: str, inventory: list[dict]) -> str:
    """Return the asset code that best matches a free-text asset name, or ''."""
    if not name:
        return ""
    best, best_score = "", 0
    for a in inventory:
        if same_asset(a["name"], name):
            return a["code"]
        score = fuzz.token_set_ratio(_key(a["name"]), _key(name))
        if score > best_score:
            best, best_score = a["code"], score
    return best if best_score >= 75 else ""
