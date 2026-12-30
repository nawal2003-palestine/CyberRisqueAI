"""Builds the CONTENT of the deliverables from the database.

All numbers and tables come from the database (computed by Python), never
from free LLM text. The content is a simple list of blocks rendered later to
DOCX and PDF (render.py) and to XLSX (register.py).
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Assessment, Asset, AuditLog, Document, Fact, Risk, Treatment
from app.engine.risk_engine import RiskEngine
from app.schemas.config_schema import load_config_from_text

# Block helpers -------------------------------------------------------------
def H1(t): return {"type": "h1", "text": t}
def H2(t): return {"type": "h2", "text": t}
def P(t): return {"type": "p", "text": t}
def NOTE(t): return {"type": "note", "text": t}
def BUL(items): return {"type": "bullets", "items": list(items)}
def TAB(headers, rows, widths=None): return {"type": "table", "headers": headers, "rows": rows, "widths": widths}
def BREAK(): return {"type": "pagebreak"}


def collect(db: Session, a: Assessment) -> dict:
    config = load_config_from_text(a.config_yaml)
    engine = RiskEngine(config)
    q = lambda M: list(db.scalars(select(M).where(M.assessment_id == a.id)))
    risks = q(Risk)
    risks.sort(key=lambda r: (-r.score, r.code))
    treatments = {t.risk_code: t for t in q(Treatment)}
    facts = {f.id: f for f in q(Fact)}
    assets = sorted(q(Asset), key=lambda x: x.code)
    docs = list(db.scalars(select(Document).where(Document.assessment_id == a.id)))
    injections = list(db.scalars(select(AuditLog).where(AuditLog.assessment_id == a.id,
                                                        AuditLog.field == "prompt_injection_removed")))
    active = [r for r in risks if r.validation_status != "rejected"]
    return {"a": a, "config": config, "engine": engine, "risks": active, "rejected_risks": [r for r in risks if r not in active],
            "treatments": treatments, "facts": facts, "assets": assets, "docs": docs, "injections": injections,
            "asset_names": {x.code: x.name for x in assets},
            "date": datetime.now(timezone.utc).strftime("%d %B %Y")}


def _stats(d) -> dict:
    by_level = {lvl.level: 0 for lvl in d["config"].risk_calculation.levels}
    for r in d["risks"]:
        by_level[r.level] = by_level.get(r.level, 0) + 1
    validated = sum(1 for r in d["risks"] if r.validation_status == "validated")
    return {"by_level": by_level, "validated": validated, "total": len(d["risks"])}


def matrix_block(d, residual=False) -> dict:
    pts = []
    for r in d["risks"]:
        if residual:
            t = d["treatments"].get(r.code)
            if t:
                pts.append((t.residual_likelihood, t.residual_impact, r.code))
        else:
            pts.append((r.likelihood, r.impact, r.code))
    cells = d["engine"].matrix(pts)
    return {"type": "matrix", "cells": cells, "lmax": d["config"].likelihood_max, "imax": d["config"].impact_max,
            "levels": [lvl.level for lvl in d["config"].risk_calculation.levels],
            "title": "Residual risk matrix (expected)" if residual else "Initial risk matrix"}


def evidence_ref(d, fact_ids) -> str:
    refs = []
    for i in fact_ids or []:
        f = d["facts"].get(i)
        if f:
            refs.append(f"F{f.id} ({f.document}, p.{f.page})")
    return "; ".join(refs) or "None"


# ===========================================================================
# Deliverable 1 - Cybersecurity Risk Assessment Report
# ===========================================================================
def assessment_report(d) -> dict:
    a, cfg, ctx = d["a"], d["config"], d["a"].context or {}
    st = _stats(d)
    org = ctx.get("organisation_name") or "the organisation"
    blocks = []

    # 1. Executive summary
    blocks.append(H1("1. Executive summary"))
    lvl_txt = ", ".join(f"{n} {k}" for k, n in st["by_level"].items())
    top = [r for r in d["risks"] if not r.acceptable][:5]
    blocks.append(P(f"This report presents the cybersecurity risk assessment of {org}, carried out with an "
                    f"{cfg.assessment.methodology}. {st['total']} risk scenarios were identified and analysed "
                    f"({lvl_txt}). {sum(1 for r in d['risks'] if not r.acceptable)} risks exceed the acceptance "
                    f"criteria and require treatment."))
    if top:
        blocks.append(P("The highest priority risks are:"))
        blocks.append(BUL(f"{r.code} - {r.threat_event} affecting {d['asset_names'].get(r.asset_code, r.asset_code)} "
                          f"(score {r.score}, {r.level})" for r in top))
    blocks.append(P(f"Validation status: {st['validated']} of {st['total']} risks have been validated by an analyst. "
                    "Residual risk values are expected values that must be confirmed after the controls are implemented."))

    # 2. Context
    blocks.append(H1("2. Organisation context"))
    if ctx:
        blocks.append(TAB(["Parameter", "Information"], [
            ["Organisation", ctx.get("organisation_name", "")], ["Industry", ctx.get("industry", "")],
            ["Size", ctx.get("size", "")], ["Main activities", ctx.get("main_activities", "")],
            ["Critical services", ", ".join(ctx.get("critical_services", []))]], [4, 12]))
        blocks.append(P(ctx.get("summary", "")))
    blocks.append(H2("Source documents"))
    blocks.append(TAB(["Document", "Type", "Pages", "OCR pages", "SHA-256 (first 16 chars)"],
                      [[x.filename, x.file_type.upper(), str(x.page_count), str(x.ocr_pages), x.sha256[:16]] for x in d["docs"]],
                      [5.5, 1.6, 1.6, 2, 5.3]))

    # 3. Scope
    blocks.append(H1("3. Scope"))
    blocks.append(P(cfg.scope.description.strip()))
    blocks.append(TAB(["Included", "Excluded"], [["\n".join(cfg.scope.included), "\n".join(cfg.scope.excluded) or "-"]], [8, 8]))

    # 4. Methodology
    blocks.append(H1("4. Methodology and risk criteria"))
    blocks.append(P(f"Methodology: {cfg.assessment.methodology}. The assessment follows these steps: context establishment, "
                    "asset identification, threat and vulnerability identification, risk scenario construction, risk "
                    "analysis, risk evaluation, risk treatment and residual risk estimation."))
    blocks.append(P("Process automation: a local Large Language Model extracts facts from the documents (each fact must "
                    "quote its source; quotes are automatically verified against the document text), builds risk "
                    "scenarios and proposes likelihood, impact and treatments. Scores, levels and acceptance decisions "
                    "are calculated by a deterministic rule engine from the criteria below. An analyst validates the results."))
    for name in ("likelihood", "impact"):
        blocks.append(H2(f"{name.capitalize()} scale"))
        blocks.append(TAB(["Value", "Level", "Meaning"],
                          [[str(k), v.label, v.meaning] for k, v in sorted(cfg.scales[name].items())], [1.5, 3, 11.5]))
    blocks.append(H2("Risk calculation and acceptance criteria"))
    rows, prev = [], cfg.risk_calculation.max_score
    for lvl in cfg.risk_calculation.levels:
        rule = cfg.acceptance_criteria[lvl.level]
        rows.append([lvl.level, f"{lvl.min} - {prev}", "Yes" if rule.acceptable else "No", rule.decision,
                     f"{rule.deadline_days} days" if rule.deadline_days else "-", rule.approval])
        prev = lvl.min - 1
    blocks.append(P(f"Risk score = {cfg.risk_calculation.formula} (maximum {cfg.risk_calculation.max_score})."))
    blocks.append(TAB(["Level", "Score", "Acceptable", "Decision", "Deadline", "Approval"], rows, [2, 1.8, 2, 5.2, 2, 3]))

    # 5. Assets
    blocks.append(H1("5. Asset inventory"))
    blocks.append(TAB(["ID", "Asset", "Category", "Criticality", "C", "I", "A"],
                      [[x.code, x.name, x.category, x.criticality, x.confidentiality, x.integrity, x.availability]
                       for x in d["assets"]], [1.2, 6, 2.6, 2.2, 1.3, 1.3, 1.4]))

    # 6-7. Threats and vulnerabilities
    facts = [f for f in d["facts"].values() if f.evidence_valid and f.duplicate_of is None and f.status != "rejected"]
    blocks.append(H1("6. Existing security controls"))
    ctrl = [f for f in facts if f.type == "control"]
    blocks.append(TAB(["Ref", "Existing control", "Asset", "Source"],
                      [[f"F{f.id}", f.description, f.asset_code or "-", f"{f.document} p.{f.page}"] for f in ctrl] or [["-", "No control identified", "", ""]],
                      [1.3, 9, 1.7, 4]))
    blocks.append(H1("7. Threats and vulnerabilities"))
    blocks.append(H2("Threats and past incidents"))
    thr = [f for f in facts if f.type in ("threat", "incident")]
    blocks.append(TAB(["Ref", "Type", "Description", "Source"],
                      [[f"F{f.id}", f.type, f.description, f"{f.document} p.{f.page}"] for f in thr] or [["-", "", "None identified", ""]],
                      [1.3, 1.8, 9, 3.9]))
    blocks.append(H2("Vulnerabilities"))
    vul = [f for f in facts if f.type == "weakness"]
    blocks.append(TAB(["Ref", "Vulnerability", "Asset", "Confidence", "Source"],
                      [[f"F{f.id}", f.description, f.asset_code or "-", f.confidence, f"{f.document} p.{f.page}"] for f in vul] or [["-", "None identified", "", "", ""]],
                      [1.3, 7.7, 1.6, 2, 3.4]))

    # 8. Risk scenarios
    blocks.append(BREAK())
    blocks.append(H1("8. Risk scenarios and analysis"))
    for r in d["risks"]:
        blocks.append(H2(f"{r.code} - {r.threat_event} ({r.level}, score {r.score})"))
        blocks.append(TAB(["Element", "Description"], [
            ["Asset", f"{r.asset_code} - {d['asset_names'].get(r.asset_code, '')}"],
            ["Threat actor", r.threat_actor], ["Threat event", r.threat_event], ["Vulnerability", r.vulnerability],
            ["Scenario", r.scenario], ["Consequences", "; ".join(r.consequences)],
            ["CIA affected", ", ".join(r.cia_affected)],
            ["Likelihood", f"{r.likelihood} - {r.likelihood_justification}"],
            ["Impact", f"{r.impact} - {r.impact_justification}"],
            ["Score / level", f"{r.likelihood} x {r.impact} = {r.score} ({r.level})"],
            ["Evaluation", r.evaluation], ["Evidence", evidence_ref(d, r.evidence_fact_ids)],
            ["Validation", r.validation_status + (f" - {r.analyst_comment}" if r.analyst_comment else "")]], [3.5, 12.5]))

    # 9. Evaluation
    blocks.append(H1("9. Risk evaluation and prioritisation"))
    blocks.append(matrix_block(d))
    blocks.append(TAB(["Rank", "Risk", "Asset", "L", "I", "Score", "Level", "Evaluation"],
                      [[str(n), r.code, r.asset_code, str(r.likelihood), str(r.impact), str(r.score), r.level, r.evaluation]
                       for n, r in enumerate(d["risks"], start=1)], [1.1, 1.7, 1.3, 0.8, 0.8, 1.2, 1.8, 7.3]))

    # 10. Residual
    blocks.append(H1("10. Expected residual risk"))
    rows = []
    for r in d["risks"]:
        t = d["treatments"].get(r.code)
        if t:
            rows.append([r.code, f"{r.score} ({r.level})", t.option, ", ".join(c["ref"] for c in t.controls) or "-",
                         f"{t.residual_score} ({t.residual_level})"])
    blocks.append(TAB(["Risk", "Initial", "Treatment", "Controls (Annex A)", "Expected residual"], rows, [1.8, 2.8, 2.2, 5.2, 4]))
    blocks.append(matrix_block(d, residual=True))
    blocks.append(NOTE("Residual values are expected values estimated before implementation. They must be reassessed "
                       "once the controls are implemented and their effectiveness verified."))

    # 11. Gaps & limitations
    blocks.append(H1("11. Information gaps and limitations"))
    blocks.append(P("The following information was not available in the case study. It should be requested from the "
                    "organisation because it may change the results:"))
    blocks.append(BUL(a.information_gaps or ["No information gap recorded."]))
    blocks.append(BUL([
        "The assessment is based only on the documents provided; no technical testing was performed.",
        "Findings were extracted with the help of a local AI model and verified against the source text; "
        "risks not validated by an analyst must be considered provisional.",
        "Proposed controls refer to ISO/IEC 27001:2022 Annex A. This does not mean the organisation is compliant with the standard."]
        + ([f"{len(d['injections'])} sentence(s) of the documents contained instructions addressed to automated "
            "analysis tools (prompt injection). They were removed before the AI analysis and are listed in the audit log."]
           if d.get("injections") else [])))

    # 12. Conclusion
    blocks.append(H1("12. Conclusion"))
    crit = [r for r in d["risks"] if not r.acceptable]
    blocks.append(P(f"{len(crit)} of {len(d['risks'])} risks are above the acceptance threshold. The Risk Treatment Plan "
                    "describes the actions, owners and deadlines proposed to bring them to an acceptable level. "
                    "Risks should be reviewed at least once a year and after any significant change."))

    # Appendix
    blocks.append(BREAK())
    blocks.append(H1("Appendix A - Evidence table"))
    blocks.append(TAB(["Ref", "Type", "Quote from the source document", "Source", "Match"],
                      [[f"F{f.id}", f.type, f"\"{f.quote}\"", f"{f.document} p.{f.page}", f"{f.match_score:.0f}%"] for f in facts],
                      [1.2, 1.6, 8.6, 3.2, 1.4]))
    return {"title": "Cybersecurity Risk Assessment Report", "subtitle": org, "assessment": a.name,
            "date": d["date"], "blocks": blocks}


# ===========================================================================
# Deliverable 3 - Risk Treatment Plan
# ===========================================================================
def treatment_plan(d) -> dict:
    ctx = d["a"].context or {}
    org = ctx.get("organisation_name") or "the organisation"
    blocks = [H1("1. Purpose"),
              P(f"This Risk Treatment Plan describes the actions proposed to treat the cybersecurity risks of {org} "
                "identified in the Cybersecurity Risk Assessment Report. All actions have the status 'Proposed' until "
                "they are approved by the risk owners and management."),
              H1("2. Summary of treatment actions")]
    rows = []
    for r in d["risks"]:
        t = d["treatments"].get(r.code)
        if not t:
            continue
        rows.append([r.code, r.level, t.option, ", ".join(c["ref"] for c in t.controls) or "-", t.priority,
                     f"{t.deadline_days} d" if t.deadline_days else "-", t.residual_level, t.status])
    blocks.append(TAB(["Risk", "Level", "Option", "Controls", "Priority", "Deadline", "Exp. residual", "Status"],
                      rows, [1.6, 1.7, 1.6, 3.5, 1.5, 1.6, 2.2, 2.3]))
    blocks.append(H1("3. Detailed treatment actions"))
    for r in d["risks"]:
        t = d["treatments"].get(r.code)
        if not t:
            continue
        blocks.append(H2(f"{r.code} - {r.threat_event} on {d['asset_names'].get(r.asset_code, r.asset_code)}"))
        ctrl = "\n".join(f"{c['ref']} {c['title']}: {c.get('rationale', '')}" for c in t.controls) or "-"
        blocks.append(TAB(["Field", "Value"], [
            ["Risk description", r.scenario], ["Initial risk", f"L{r.likelihood} x I{r.impact} = {r.score} ({r.level})"],
            ["Treatment option", t.option], ["Action", t.action_summary], ["Controls (Annex A)", ctrl],
            ["Risk owner", t.risk_owner or "To be assigned"], ["Action owner", t.action_owner or "To be assigned"],
            ["Priority / deadline", f"{t.priority} / {t.deadline_days} days" if t.deadline_days else f"{t.priority} / -"],
            ["Expected residual risk", f"L{t.residual_likelihood} x I{t.residual_impact} = {t.residual_score} ({t.residual_level})"],
            ["Justification", t.residual_justification], ["Secondary risks", "; ".join(t.secondary_risks) or "None identified"],
            ["Status", t.status], ["Validation", t.validation_status + (" - " + "; ".join(t.warnings) if t.warnings else "")]],
            [4, 12]))
    blocks.append(H1("4. Monitoring and review"))
    blocks.append(BUL(["Action owners report progress to the risk owner; status moves Proposed > Approved > In progress > Implemented > Verified.",
                       "After implementation, the effectiveness of each control is verified and the residual risk is reassessed.",
                       "Risks are reviewed at least annually, and after any major change in infrastructure, threats or incidents.",
                       "Any residual risk above the acceptance criteria requires a formal acceptance decision by the authorised person."]))
    return {"title": "Risk Treatment Plan", "subtitle": org, "assessment": d["a"].name, "date": d["date"], "blocks": blocks}
