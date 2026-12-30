"""The risk assessment pipeline. One function per stage.

Each stage reads its inputs from the database, writes its outputs to the
database, and can be re-run on its own (it first clears its previous outputs
and those of the following stages). n8n calls these stages one by one through
the API; the "run_all" helper runs them in sequence without n8n.
"""
from __future__ import annotations

import re
import logging
from pathlib import Path
from typing import Callable, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import Assessment, Asset, AuditLog, Chunk, Document, Fact, LLMCall, Page, Risk, Treatment
from app.engine.risk_engine import RiskEngine
from app.ingestion.chunker import chunk_pages
from app.ingestion.parser import parse_document
from app.ingestion.sentences import (batch_sentences, decode_batch, encode_batch, is_injection,
                                     is_sentence_chunk, split_sentences)
from app.llm import prompts
from app.llm.client import CallRecord, ContextTooLongError, LLMError, OllamaClient
from app.schemas.config_schema import AssessmentConfig, load_catalogue, load_config_from_text
from app.schemas.llm_schemas import (ContextAnalysis, FactExtraction, ScenarioAnalysis, SentenceExtraction,
                                     TreatmentAnalysis)
from app.settings import settings
from app.validation.consolidation import build_inventory, deduplicate, match_asset
from app.validation.evidence import normalize, verify_quote
from rapidfuzz import fuzz

from app.validation.fact_typing import (clean_vulnerability, correct_type, gap_is_answered, guess_category,
                                        org_name_from_title, short_asset_name, size_from_text)

log = logging.getLogger(__name__)

STAGES = ["ingest", "extract", "consolidate", "context", "scenarios", "score", "treat", "residual"]
TREATMENT_BATCH = 4
CONTEXT_EXCERPT_CHARS = 2500
CONTEXT_ASSET_BATCH = 12
SCENARIO_WEAKNESS_BATCH = 5
MAX_WEAKNESSES = 20
SCENARIO_ASSET_BATCH = 3
MAX_SCENARIOS = 20


class StageError(RuntimeError):
    pass


# =========================================================================
# helpers
# =========================================================================
def get_config(a: Assessment) -> AssessmentConfig:
    return load_config_from_text(a.config_yaml)


def make_llm(db: Session, a: Assessment, config: AssessmentConfig) -> OllamaClient:
    def record(rec: CallRecord):
        db.add(LLMCall(assessment_id=a.id, **rec.model_dump()))
        db.commit()
    return OllamaClient(settings.OLLAMA_URL, settings.OLLAMA_MODEL, settings.OLLAMA_NUM_CTX,
                        settings.OLLAMA_TIMEOUT, config.llm.temperature, config.llm.max_retries, on_call=record,
                        keep_alive=settings.OLLAMA_KEEP_ALIVE, num_predict=settings.OLLAMA_NUM_PREDICT)


def audit(db: Session, assessment_id: int, entity: str, entity_id, field: str, old, new, actor="system"):
    db.add(AuditLog(assessment_id=assessment_id, entity=entity, entity_id=str(entity_id), field=field,
                    old_value="" if old is None else str(old), new_value="" if new is None else str(new), actor=actor))


def clear_from(db: Session, a: Assessment, stage: str):
    """Delete the outputs of `stage` and of every following stage."""
    idx = STAGES.index(stage)
    later = set(STAGES[idx:])
    if "residual" in later or "treat" in later:
        db.execute(delete(Treatment).where(Treatment.assessment_id == a.id))
    if "scenarios" in later:
        db.execute(delete(Risk).where(Risk.assessment_id == a.id))
    if "context" in later:
        a.context, a.information_gaps = {}, []
    if "consolidate" in later:
        db.execute(delete(Asset).where(Asset.assessment_id == a.id))
    if "extract" in later:
        db.execute(delete(Fact).where(Fact.assessment_id == a.id))
        for c in db.scalars(select(Chunk).where(Chunk.assessment_id == a.id)):
            c.processed = False
    if "ingest" in later:
        db.execute(delete(Chunk).where(Chunk.assessment_id == a.id))
        for d in a.documents:
            db.execute(delete(Page).where(Page.document_id == d.id))
    db.commit()


def valid_facts(db: Session, a: Assessment) -> list[Fact]:
    return list(db.scalars(select(Fact).where(
        Fact.assessment_id == a.id, Fact.evidence_valid.is_(True), Fact.duplicate_of.is_(None),
        Fact.status != "rejected").order_by(Fact.id)))


def _fits(llm, system: str, user: str) -> bool:
    """True when the prompt fits in the model context window (same estimate as the LLM client)."""
    from app.llm.client import OUTPUT_TOKEN_RESERVE, estimate_tokens
    num_ctx = getattr(llm, "num_ctx", None) or settings.OLLAMA_NUM_CTX
    return estimate_tokens(system) + estimate_tokens(user) + OUTPUT_TOKEN_RESERVE <= num_ctx


def _fit(llm, build, items: list, minimum: int = 1):
    """build(items) -> (system, user). Removes items from the end until the prompt fits."""
    n = len(items)
    while True:
        system, user = build(items[:n])
        if _fits(llm, system, user) or n <= minimum:
            return system, user, n
        n = max(minimum, int(n * 0.75))


def fact_base(facts: list[Fact]) -> list[dict]:
    return [{"id": f.id, "type": f.type, "description": f.description,
             "asset_id": f.asset_code or None, "confidence": f.confidence, "page": f.page} for f in facts]


def asset_list(db: Session, a: Assessment, with_class: bool = False) -> list[dict]:
    out = []
    for x in db.scalars(select(Asset).where(Asset.assessment_id == a.id).order_by(Asset.code)):
        d = {"asset_id": x.code, "name": x.name, "category": x.category}
        if with_class:
            d.update(criticality=x.criticality, C=x.confidentiality, I=x.integrity, A=x.availability)
        out.append(d)
    return out


# =========================================================================
# Stage 1 - ingest: parse documents page by page, build chunks
# =========================================================================
def stage_ingest(db: Session, a: Assessment, llm=None) -> dict:
    config = get_config(a)
    if not a.documents:
        raise StageError("No document uploaded for this assessment")
    clear_from(db, a, "ingest")
    total_pages = total_chunks = total_sentences = injections = 0
    for d in a.documents:
        data = Path(d.path).read_bytes()
        parsed = parse_document(data, d.filename, settings.OCR_LANG)
        for p in parsed.pages:
            db.add(Page(document_id=d.id, page_number=p.number, text=p.text, ocr=p.ocr))
        d.page_count, d.ocr_pages = len(parsed.pages), parsed.ocr_pages
        if config.llm.extraction_mode == "sentences":
            sentences = []
            for snt in split_sentences([(p.number, p.text) for p in parsed.pages]):
                if is_injection(snt.text):          # prompt injection: never shown to the LLM
                    injections += 1
                    audit(db, a.id, "document", d.id, "prompt_injection_removed", "",
                          f"p.{snt.page}: {snt.text[:300]}")
                    continue
                sentences.append(snt)
            total_sentences += len(sentences)
            for i, batch in enumerate(batch_sentences(sentences, config.llm.sentences_per_call)):
                db.add(Chunk(assessment_id=a.id, document_id=d.id, index=i, page_start=batch[0].page,
                             page_end=batch[-1].page, text=encode_batch(batch)))
                total_chunks += 1
        else:
            chunks = chunk_pages([(p.number, p.text) for p in parsed.pages],
                                 config.llm.chunk_tokens, config.llm.chunk_overlap_tokens)
            for c in chunks:
                db.add(Chunk(assessment_id=a.id, document_id=d.id, index=c.index,
                             page_start=c.page_start, page_end=c.page_end, text=c.text))
            total_chunks += len(chunks)
        total_pages += len(parsed.pages)
    db.commit()
    return {"documents": len(a.documents), "pages": total_pages, "chunks": total_chunks,
            "sentences": total_sentences, "prompt_injections_removed": injections}


# =========================================================================
# Stage 2 - extract (LLM pass 1): facts with quotes, one call per chunk
# =========================================================================
def stage_extract(db: Session, a: Assessment, llm=None,
                  progress: Optional[Callable[[int, int], None]] = None) -> dict:
    config = get_config(a)
    llm = llm or make_llm(db, a, config)
    chunks = list(db.scalars(select(Chunk).where(Chunk.assessment_id == a.id).order_by(Chunk.document_id, Chunk.index)))
    if not chunks:
        raise StageError("Run the 'ingest' stage first")
    clear_from(db, a, "consolidate")
    docs = {d.id: d.filename for d in a.documents}
    todo = [c for c in chunks if not c.processed]      # resumable: skips chunks already done
    n_facts = 0
    for i, c in enumerate(todo, start=1):
        if is_sentence_chunk(c.text):
            batch = {snt.id: snt for snt in decode_batch(c.text)}
            system, user = prompts.sentence_extraction_prompts(
                a.instructions, config, [(x.id, x.page, x.text) for x in batch.values()], docs[c.document_id])
            result = llm.generate("extract", system, user, SentenceExtraction)
            for f in result.facts:
                snt = batch.get(f.sentence_id)
                if snt is None:                                    # unknown sentence number: ignored
                    continue
                # Fast extraction: the model only labels the sentence; the sentence itself (exact text
                # of the document) becomes the description, except for assets that get a short name.
                desc = f.description.strip()
                if not desc:
                    desc = ((f.related_asset or "").strip() or short_asset_name(snt.text)) if f.type == "asset" \
                        else snt.text.strip()
                db.add(Fact(assessment_id=a.id, chunk_id=c.id, type=f.type, description=desc[:400],
                            related_asset=(f.related_asset or "").strip(), asset_category=f.asset_category or "",
                            confidence=f.confidence, quote=snt.text, document=docs[c.document_id], page=snt.page))
                n_facts += 1
        else:
            system, user = prompts.extraction_prompts(a.instructions, config, c.text, docs[c.document_id])
            result: FactExtraction = llm.generate("extract", system, user, FactExtraction)
            for f in result.facts:
                page = f.page if c.page_start <= f.page <= c.page_end else c.page_start
                db.add(Fact(assessment_id=a.id, chunk_id=c.id, type=f.type, description=f.description.strip(),
                            related_asset=(f.related_asset or "").strip(), asset_category=f.asset_category or "",
                            confidence=f.confidence, quote=f.quote.strip(), document=docs[c.document_id], page=page))
                n_facts += 1
        c.processed = True
        db.commit()
        if progress:
            progress(i, len(todo))
    total = db.query(Fact).filter(Fact.assessment_id == a.id).count()
    return {"chunks_processed": len(todo), "new_facts": n_facts, "total_facts": total}


# =========================================================================
# Stage 3 - consolidate: verify evidence, remove duplicates, asset inventory
# =========================================================================
def stage_consolidate(db: Session, a: Assessment, llm=None) -> dict:
    config = get_config(a)
    clear_from(db, a, "consolidate")
    facts = list(db.scalars(select(Fact).where(Fact.assessment_id == a.id).order_by(Fact.id)))
    if not facts:
        raise StageError("No facts: run the 'extract' stage first")

    # 1. evidence check against the real page text
    pages_by_doc: dict[str, dict[int, str]] = {}
    for d in a.documents:
        pages = db.scalars(select(Page).where(Page.document_id == d.id))
        pages_by_doc[d.filename] = {p.page_number: p.text for p in pages}
    rejected = 0
    for f in facts:
        f.duplicate_of, f.asset_code = None, ""
        ok, score, page = verify_quote(f.quote, pages_by_doc.get(f.document, {}), f.page,
                                       config.evidence.quote_match_threshold)
        f.evidence_valid, f.match_score = ok, score
        if ok:
            f.page = page
            if f.status == "rejected":
                f.status = "pending"
        elif config.evidence.require_quote:
            f.status = "rejected"
            rejected += 1

    # 2. deterministic correction of frequent type confusions (weakness labelled as asset...)
    retyped = 0
    for f in facts:
        if not f.evidence_valid:
            continue
        new_type, reason = correct_type(f.type, f.description, f.quote)
        if new_type != f.type:
            audit(db, a.id, "fact", f.id, "type", f.type, f"{new_type} ({reason})")
            if f.type == "asset" and not f.related_asset:
                f.related_asset = ""
            f.type, f.asset_category = new_type, ("" if new_type != "asset" else f.asset_category)
            retyped += 1

    # 3. duplicates
    good = [f for f in facts if f.evidence_valid]
    dup = deduplicate([{"id": f.id, "type": f.type, "description": f.description, "quote": f.quote} for f in good])
    for f in good:
        if f.id in dup:
            f.duplicate_of = dup[f.id]
    kept = [f for f in good if f.duplicate_of is None]

    # 4. asset inventory: explicit assets first, then assets referenced by other facts
    asset_items = [{"id": f.id, "description": f.description,
                    "related_asset": short_asset_name(f.related_asset or f.description),
                    "asset_category": f.asset_category} for f in kept if f.type == "asset"]
    asset_items += [{"id": f.id, "description": f.related_asset, "related_asset": short_asset_name(f.related_asset),
                     "asset_category": ""} for f in kept if f.type != "asset" and f.related_asset]
    inventory = build_inventory(asset_items)
    for g in inventory:                      # readable category even when the model gave none
        if g["category"] not in config.asset_categories:
            g["category"] = guess_category(g["name"], config.asset_categories)
    explicit_ids = {f.id for f in kept if f.type == "asset"}
    for g in inventory:
        db.add(Asset(assessment_id=a.id, code=g["code"], name=g["name"], category=g["category"],
                     fact_ids=[i for i in g["fact_ids"] if i in explicit_ids]))
    for f in kept:
        f.asset_code = match_asset(f.related_asset or (f.description if f.type == "asset" else ""), inventory)
    db.commit()
    return {"facts": len(facts), "evidence_rejected": rejected, "types_corrected": retyped,
            "duplicates": len(dup), "valid_facts": len(kept), "assets": len(inventory)}


# =========================================================================
# Stage 4 - context (LLM pass 2a): organisation context, asset classification, gaps
# =========================================================================
def stage_context(db: Session, a: Assessment, llm=None) -> dict:
    config = get_config(a)
    llm = llm or make_llm(db, a, config)
    facts = valid_facts(db, a)
    assets = asset_list(db, a)
    if not assets:
        raise StageError("No assets: run the 'consolidate' stage first")
    excerpt = ""
    for d in a.documents:
        pages = db.scalars(select(Page).where(Page.document_id == d.id).order_by(Page.page_number))
        excerpt += "\n".join(p.text for p in pages)
        if len(excerpt) >= CONTEXT_EXCERPT_CHARS:
            break
    excerpt = excerpt[:CONTEXT_EXCERPT_CHARS]
    system, user = prompts.context_prompts(a.instructions, config, fact_base(facts), assets, excerpt)
    if _fits(llm, system, user):                     # short documents: one call
        result: ContextAnalysis = llm.generate("context", system, user, ContextAnalysis)
        results = [result]
    else:
        # Long documents: the context is established with the context facts, then the assets are
        # classified group by group, each group with the facts that concern it.
        log.info("Large fact base (%s facts): context and asset classification in several calls", len(facts))
        ctx_facts = fact_base([f for f in facts if f.type == "context"])
        results = []
        for i in range(0, len(assets), CONTEXT_ASSET_BATCH):
            group = assets[i:i + CONTEXT_ASSET_BATCH]
            codes = {x["asset_id"] for x in group}
            related = fact_base([f for f in facts if f.asset_code in codes and f.type != "context"])
            head = ctx_facts if i == 0 else ctx_facts[:12]
            items = head + related
            s_, u_, _ = _fit(llm, lambda it: prompts.context_prompts(
                a.instructions, config, it, group, excerpt if i == 0 else ""), items, minimum=3)
            if not _fits(llm, s_, u_):
                s_, u_ = prompts.context_prompts(a.instructions, config, items[:3], group, "")
            results.append(llm.generate("context", s_, u_, ContextAnalysis))
        result = results[0]
        result.information_gaps = list(dict.fromkeys(g for r in results for g in r.information_gaps))[:10]
        result.assets = [x for r in results for x in r.assets]
    ctx = result.context.model_dump()
    # Deterministic fallbacks when the model leaves the identity of the organisation empty
    first_page = ""
    if a.documents:
        pg = db.scalars(select(Page).where(Page.document_id == a.documents[0].id).order_by(Page.page_number)).first()
        first_page = pg.text if pg else ""
    def _unknown(v):
        return not v or str(v).strip().lower() in {"unknown", "n/a", "none", "not specified", "-"}
    if _unknown(ctx.get("organisation_name")):
        ctx["organisation_name"] = org_name_from_title(first_page) or ctx.get("organisation_name") or "Unknown"
    if _unknown(ctx.get("size")):
        ctx["size"] = size_from_text(excerpt) or ctx.get("size") or "Unknown"
    a.context = ctx
    # An "information gap" that the document actually answers is removed.
    fact_texts = [f"{f.description} {f.quote}".lower() for f in facts]
    a.information_gaps = [g for g in result.information_gaps if not gap_is_answered(g, fact_texts)][:8]
    by_code = {x.code: x for x in db.scalars(select(Asset).where(Asset.assessment_id == a.id))}
    classified = set()
    for c in result.assets:
        x = by_code.get(c.asset_id)
        if not x:
            continue
        crit = c.criticality if c.criticality in config.criticality_levels else "Medium"
        x.criticality, x.confidentiality, x.integrity, x.availability = crit, c.confidentiality, c.integrity, c.availability
        x.justification = c.justification
        if c.category in config.asset_categories:
            x.category = c.category
        classified.add(x.code)
    for x in by_code.values():                       # never leave an asset unclassified
        if not x.criticality:
            x.criticality = "Medium"
            x.justification = "Not classified by the AI - to be validated by the analyst."
    db.commit()
    return {"assets_classified": len(classified), "assets": len(by_code), "information_gaps": len(a.information_gaps)}


# =========================================================================
# Stage 5 - scenarios (LLM pass 2b): risk scenarios with proposed L and I
# =========================================================================
def stage_scenarios(db: Session, a: Assessment, llm=None) -> dict:
    config = get_config(a)
    llm = llm or make_llm(db, a, config)
    engine = RiskEngine(config)
    clear_from(db, a, "scenarios")
    facts = valid_facts(db, a)
    assets = asset_list(db, a, with_class=True)
    if not assets:
        raise StageError("No assets: run the previous stages first")
    weakness_ids = {f.id for f in facts if f.type in ("weakness", "incident", "threat")}
    valid_ids = {f.id for f in facts}
    asset_codes = {x["asset_id"] for x in assets}

    weakness_facts = [f for f in facts if f.type == "weakness"]
    weak_payload = [{"id": f.id, "description": f.description, "asset_id": f.asset_code or None}
                    for f in weakness_facts]

    # Long documents: the organisation context is not needed to build scenarios and is left out
    scen_facts = [f for f in facts if f.type != "context"] if len(facts) > 60 else facts
    crit_rank = {lvl: i for i, lvl in enumerate(reversed(config.criticality_levels))}   # Critical = 0
    asset_crit = {x["asset_id"]: x.get("criticality", "") for x in assets}
    if len(weak_payload) > MAX_WEAKNESSES:           # keep the weaknesses of the most critical assets
        weak_payload = sorted(weak_payload, key=lambda w: crit_rank.get(asset_crit.get(w["asset_id"]), 50))
        weak_payload = weak_payload[:MAX_WEAKNESSES]
    support = [f for f in scen_facts if f.type in ("incident", "threat", "control")]

    def bounded_call(weak_group):
        """One scenario call that always fits: the weaknesses of the group, the assets they concern
        (plus the most critical ones), and the incidents, threats and controls that help."""
        codes = {w["asset_id"] for w in weak_group if w["asset_id"]}
        top = sorted(assets, key=lambda x: crit_rank.get(x.get("criticality"), 50))
        group_assets = [x for x in assets if x["asset_id"] in codes] + \
                       [x for x in top if x["asset_id"] not in codes][:max(0, 15 - len(codes))]
        ids = {w["id"] for w in weak_group}
        items = fact_base([f for f in scen_facts if f.id in ids]) + fact_base(
            sorted(support, key=lambda f: (f.asset_code not in codes, f.type != "incident")))
        n_weak = len(fact_base([f for f in scen_facts if f.id in ids]))
        for ga in (group_assets, [x for x in assets if x["asset_id"] in codes] or assets[:3]):
            s_, u_, _ = _fit(llm, lambda it: prompts.scenario_prompts(a.instructions, config, it, ga,
                                                                      weak_group), items, minimum=n_weak)
            if _fits(llm, s_, u_):
                return llm.generate("scenarios", s_, u_, ScenarioAnalysis).scenarios
        if len(weak_group) > 1:      # still too large: split the group in two
            half = len(weak_group) // 2
            return bounded_call(weak_group[:half]) + bounded_call(weak_group[half:])
        return llm.generate("scenarios", s_, u_, ScenarioAnalysis).scenarios

    scenarios = []
    s_all, u_all = prompts.scenario_prompts(a.instructions, config, fact_base(scen_facts), assets, weak_payload)
    first_facts, first_assets = fact_base(scen_facts), assets
    if _fits(llm, s_all, u_all):
        scenarios = llm.generate("scenarios", s_all, u_all, ScenarioAnalysis).scenarios
    else:
        log.info("Large fact base: scenarios built weakness group by weakness group")
        groups = [weak_payload[i:i + SCENARIO_WEAKNESS_BATCH]
                  for i in range(0, len(weak_payload), SCENARIO_WEAKNESS_BATCH)] or [[]]
        for g in groups:
            scenarios += bounded_call(g)

    # Coverage: one more call for the weaknesses that no scenario exploits yet.
    def covered_ids(scs):
        ids = set()
        for sc in scs:
            if sc.weakness_fact_id in weakness_ids:
                ids.add(sc.weakness_fact_id)
            ids.update(i for i in sc.evidence_fact_ids if i in {w["id"] for w in weak_payload})
        return ids
    missing = [w for w in weak_payload if w["id"] not in covered_ids(scenarios)]
    coverage_call = False
    if missing and len(scenarios) < MAX_SCENARIOS:
        try:   # smaller prompt: only the missing weaknesses and the facts that help to build scenarios
            scenarios += bounded_call(missing[:4])
            coverage_call = True
        except LLMError as exc:      # the coverage call is a bonus: its failure never stops the analysis
            log.warning("Coverage call skipped: %s", exc)

    # Deterministic clean-up of each proposal:
    #  - "Weakness ID: 14 - ..." prefixes removed from the vulnerability;
    #  - scenario linked to the weakness fact that its vulnerability describes;
    #  - asset corrected when the scenario names another system explicitly (e.g. "SRV-03").
    weak_by_id = {f.id: f for f in weakness_facts}
    asset_names = {x["asset_id"]: x["name"] for x in assets}
    for sc in scenarios:
        sc.vulnerability = clean_vulnerability(sc.vulnerability)
        if sc.weakness_fact_id not in weak_by_id and weak_by_id:
            best = max(weak_by_id.values(), key=lambda f: fuzz.token_set_ratio(sc.vulnerability, f.description))
            if fuzz.token_set_ratio(sc.vulnerability, best.description) >= 75:
                sc.weakness_fact_id = best.id
        named = set(re.findall(r"\b[A-Z]{2,}-\d+\b", f"{sc.threat_event} {sc.scenario}"))
        current = asset_names.get(sc.asset_id, "")
        if named and not any(n in current for n in named):
            hits = [code for code, nm in asset_names.items() if any(n in nm for n in named)]
            if len(hits) == 1:
                sc.asset_id = hits[0]

    # Deterministic de-duplication (kept on the most critical asset):
    #  - one scenario per exploited weakness fact;
    #  - same threat event + same vulnerability, or same threat event + same scenario text.
    ordered = sorted((sc for sc in scenarios if sc.asset_id in asset_codes),
                     key=lambda sc: crit_rank.get(asset_crit.get(sc.asset_id), 99))
    seen_keys: set[str] = set()
    best: dict[str, object] = {}
    for sc in ordered:
        ev = normalize(sc.threat_event)[:60]
        keys = {ev + "|v|" + normalize(sc.vulnerability)[:60], ev + "|s|" + normalize(sc.scenario)[:120]}
        if sc.weakness_fact_id in weakness_ids:
            keys.add(f"w|{sc.weakness_fact_id}")
        if keys & seen_keys:
            continue
        seen_keys |= keys
        best[next(iter(sorted(keys)))] = sc
        if len(best) >= MAX_SCENARIOS:
            break
    kept_ids = {id(v) for v in best.values()}
    duplicates = sum(1 for sc in scenarios if sc.asset_id in asset_codes and id(sc) not in kept_ids)

    created = dropped = 0
    for sc in scenarios:
        if sc.asset_id not in asset_codes:
            dropped += 1
            continue
        if id(sc) not in kept_ids:
            continue
        evidence = [i for i in sc.evidence_fact_ids if i in valid_ids]
        if sc.weakness_fact_id in weakness_ids and sc.weakness_fact_id not in evidence:
            evidence.insert(0, sc.weakness_fact_id)
        comments = []
        if not evidence:
            comments.append("WARNING: no valid evidence fact cited - verify this scenario.")
        elif not any(i in weakness_ids for i in evidence):
            comments.append("Note: no weakness/incident fact cited as evidence.")
        l, i = engine.clamp_likelihood(sc.likelihood), engine.clamp_impact(sc.impact)
        if (l, i) != (sc.likelihood, sc.impact):
            comments.append(f"Values out of scale corrected ({sc.likelihood},{sc.impact}) -> ({l},{i}).")
        created += 1
        db.add(Risk(assessment_id=a.id, code=f"RS-{created:03d}", asset_code=sc.asset_id,
                    threat_actor=sc.threat_actor, threat_event=sc.threat_event, vulnerability=sc.vulnerability,
                    scenario=sc.scenario, consequences=sc.consequences, cia_affected=sorted(set(sc.cia_affected)),
                    likelihood=l, likelihood_justification=sc.likelihood_justification,
                    impact=i, impact_justification=sc.impact_justification,
                    evidence_fact_ids=evidence, analyst_comment=" ".join(comments)))
    db.commit()
    return {"scenarios_proposed": len(scenarios), "risks_created": created, "dropped_unknown_asset": dropped,
            "duplicates_merged": duplicates, "weaknesses": len(weak_payload),
            "weaknesses_covered": len(covered_ids(list(best.values()))), "coverage_call": coverage_call}


# =========================================================================
# Stage 6 - score (Python, deterministic): score, level, evaluation
# =========================================================================
def score_risk(engine: RiskEngine, r: Risk):
    res = engine.evaluate(r.likelihood, r.impact)
    r.score, r.level, r.acceptable = res.score, res.level, res.acceptable
    r.evaluation, r.deadline_days = res.evaluation, res.deadline_days


def stage_score(db: Session, a: Assessment, llm=None) -> dict:
    engine = RiskEngine(get_config(a))
    risks = list(db.scalars(select(Risk).where(Risk.assessment_id == a.id)))
    if not risks:
        raise StageError("No risks: run the 'scenarios' stage first")
    counts: dict[str, int] = {}
    for r in risks:
        score_risk(engine, r)
        counts[r.level] = counts.get(r.level, 0) + 1
    db.commit()
    return {"risks_scored": len(risks), "by_level": counts}


# =========================================================================
# Stage 7 - treat (LLM pass 3): treatment options and Annex A controls
# =========================================================================
def stage_treat(db: Session, a: Assessment, llm=None) -> dict:
    config = get_config(a)
    llm = llm or make_llm(db, a, config)
    clear_from(db, a, "treat")
    catalogue = load_catalogue(settings.CONFIG_DIR, config.treatment.control_catalogue)
    risks = list(db.scalars(select(Risk).where(Risk.assessment_id == a.id, Risk.validation_status != "rejected")))
    if not risks or not risks[0].level:
        raise StageError("Run the 'score' stage first")
    controls_in_place = [{"id": f.id, "description": f.description, "asset_id": f.asset_code or None}
                         for f in valid_facts(db, a) if f.type == "control"]

    to_treat = [r for r in risks if not r.acceptable]
    accepted = [r for r in risks if r.acceptable]
    for r in accepted:                                 # acceptable risks: retained, no LLM call
        rule = config.acceptance_criteria[r.level]
        db.add(Treatment(assessment_id=a.id, risk_code=r.code, option="Accept", controls=[],
                         action_summary=f"Retain the risk ({rule.decision}). Formal acceptance by: {rule.approval}.",
                         residual_likelihood=r.likelihood, residual_impact=r.impact,
                         residual_justification="Risk retained without additional controls.",
                         risk_owner=rule.approval, action_owner=rule.approval))

    proposed = 0
    for i in range(0, len(to_treat), TREATMENT_BATCH):
        batch = to_treat[i:i + TREATMENT_BATCH]
        cat_titles = {c["ref"]: c["title"] for c in catalogue}
        payload = [{"risk_id": r.code, "asset_id": r.asset_code, "scenario": r.scenario,
                    "vulnerability": r.vulnerability, "likelihood": r.likelihood, "impact": r.impact,
                    "level": r.level,
                    "suggested_controls": [f"{ref} {cat_titles[ref]}" for ref in config.treatment.hints_for(
                        f"{r.threat_event} {r.vulnerability} {r.scenario}") if ref in cat_titles][:6]}
                   for r in batch]
        batch_assets = {r.asset_code for r in batch}
        relevant = sorted(controls_in_place, key=lambda c: c["asset_id"] not in batch_assets)
        s, u, _ = _fit(llm, lambda it: prompts.treatment_prompts(a.instructions, config, payload, catalogue, it),
                       relevant[:40], minimum=0)
        result: TreatmentAnalysis = llm.generate("treat", s, u, TreatmentAnalysis)
        codes = {r.code for r in batch}
        seen = set()
        for t in result.treatments:
            if t.risk_id not in codes or t.risk_id in seen:
                continue
            seen.add(t.risk_id)
            db.add(Treatment(assessment_id=a.id, risk_code=t.risk_id, option=t.option,
                             controls=[c.model_dump() for c in t.controls], action_summary=t.action_summary,
                             residual_likelihood=t.residual_likelihood, residual_impact=t.residual_impact,
                             residual_justification=t.residual_justification, secondary_risks=t.secondary_risks,
                             risk_owner=t.suggested_risk_owner, action_owner=t.suggested_action_owner))
            proposed += 1
        for r in batch:                                  # the model forgot a risk
            if r.code not in seen:
                db.add(Treatment(assessment_id=a.id, risk_code=r.code, option="Reduce", controls=[],
                                 action_summary="No treatment proposed by the AI - to be defined by the analyst.",
                                 residual_likelihood=r.likelihood, residual_impact=r.impact,
                                 warnings=["Missing AI proposal"]))
    db.commit()
    return {"risks_to_treat": len(to_treat), "treatments_proposed": proposed, "risks_accepted": len(accepted)}


# =========================================================================
# Stage 8 - residual (Python): check controls, residual score, priority
# =========================================================================
def stage_residual(db: Session, a: Assessment, llm=None) -> dict:
    config = get_config(a)
    engine = RiskEngine(config)
    catalogue = {c["ref"]: c["title"] for c in load_catalogue(settings.CONFIG_DIR, config.treatment.control_catalogue)}
    risks = {r.code: r for r in db.scalars(select(Risk).where(Risk.assessment_id == a.id))}
    treatments = list(db.scalars(select(Treatment).where(Treatment.assessment_id == a.id)))
    if not treatments:
        raise StageError("Run the 'treat' stage first")
    removed_controls = 0
    for t in treatments:
        r = risks.get(t.risk_code)
        if not r:
            continue
        warnings = [w for w in (t.warnings or []) if w == "Missing AI proposal"]
        controls = []
        for c in t.controls or []:
            m = re.search(r"(\d{1,2})\.(\d{1,2})", str(c.get("ref", "")))   # "A.5.12 Classification…" -> "5.12"
            ref = f"{int(m.group(1))}.{int(m.group(2))}" if m else str(c.get("ref", "")).strip()
            if ref in catalogue:
                if ref not in [x["ref"] for x in controls]:
                    controls.append({"ref": ref, "title": catalogue[ref], "rationale": c.get("rationale", "")})
            else:
                warnings.append(f"Control '{c.get('ref')}' is not in the Annex A catalogue and was removed")
                removed_controls += 1
        if not controls and t.option in ("Reduce", "Share") and catalogue:
            # Safety net: rule-based controls from the keyword table of part A, flagged for review.
            text = " ".join([r.threat_event or "", r.vulnerability or "", r.scenario or "", t.action_summary or ""])
            for ref in config.treatment.hints_for(text)[:3]:
                if ref in catalogue:
                    controls.append({"ref": ref, "title": catalogue[ref],
                                     "rationale": "Suggested by the keyword rules of the configuration - to be confirmed"})
            if controls:
                warnings.append("No valid AI control: controls suggested by the configuration rules (to be confirmed)")
        if len(controls) > config.treatment.max_controls_per_risk:
            controls = controls[:config.treatment.max_controls_per_risk]
        t.controls = controls
        rl, ri, w = engine.residual(r.likelihood, r.impact, t.residual_likelihood, t.residual_impact)
        warnings += w
        if t.option in ("Reduce", "Share") and not controls and (rl, ri) != (r.likelihood, r.impact):
            warnings.append("Residual risk kept at the initial value: no control is proposed")
            rl, ri = r.likelihood, r.impact
        reducing = set(config.treatment.impact_reducing_controls)
        if reducing and ri < r.impact and not any(c["ref"] in reducing for c in controls):
            warnings.append(f"Residual impact kept at {r.impact}: no consequence-limiting control "
                            f"(e.g. backup, redundancy, segmentation, encryption) was proposed")
            ri = r.impact
        if t.option != "Accept" and not controls and "Missing AI proposal" not in warnings:
            warnings.append("No valid control proposed")
        res = engine.evaluate(rl, ri)
        t.residual_likelihood, t.residual_impact = rl, ri
        t.residual_score, t.residual_level = res.score, res.level
        t.priority = engine.priority(r.level)
        t.deadline_days = config.acceptance_criteria[r.level].deadline_days
        t.status = "Proposed"
        t.warnings = warnings
    a.status = "awaiting_validation"
    db.commit()
    return {"treatments": len(treatments), "invalid_controls_removed": removed_controls}


STAGE_FUNCTIONS = {
    "ingest": stage_ingest, "extract": stage_extract, "consolidate": stage_consolidate,
    "context": stage_context, "scenarios": stage_scenarios, "score": stage_score,
    "treat": stage_treat, "residual": stage_residual,
}


def run_stage(db: Session, a: Assessment, stage: str, llm=None) -> dict:
    if stage not in STAGE_FUNCTIONS:
        raise StageError(f"Unknown stage '{stage}'. Stages: {', '.join(STAGES)}")
    a.status, a.current_stage, a.error = "running", stage, ""
    db.commit()
    try:
        result = STAGE_FUNCTIONS[stage](db, a, llm=llm)
    except Exception as exc:
        db.rollback()
        a.status, a.error = "failed", f"{stage}: {exc}"
        db.commit()
        raise
    if stage != "residual":
        a.status = f"done:{stage}"
    db.commit()
    log.info("Assessment %s - stage %s done: %s", a.id, stage, result)
    return result


def run_all(db: Session, a: Assessment, llm=None, start: str = "ingest") -> dict:
    results = {}
    for stage in STAGES[STAGES.index(start):]:
        results[stage] = run_stage(db, a, stage, llm=llm)
    return results
