"""Risk Register (XLSX): Risk Register, Treatment Plan, Assets, Evidence, Criteria sheets."""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.reports.content import evidence_ref
from app.reports.render import NAVY, level_color

HEAD_FILL = PatternFill("solid", fgColor=NAVY)
HEAD_FONT = Font(bold=True, color="FFFFFF")
WRAP = Alignment(wrap_text=True, vertical="top")


def _sheet(wb, title, headers, rows, widths, level_cols=(), levels=()):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for c in ws[1]:
        c.fill, c.font, c.alignment = HEAD_FILL, HEAD_FONT, WRAP
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = WRAP
        for col in level_cols:
            c = row[col]
            if c.value in levels:
                c.fill = PatternFill("solid", fgColor=level_color(list(levels), c.value))
                c.font = Font(bold=True)
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    return ws


def to_xlsx(d: dict, path: Path):
    levels = [lvl.level for lvl in d["config"].risk_calculation.levels]
    wb = Workbook()
    wb.remove(wb.active)
    names = d["asset_names"]

    rows = []
    for r in d["risks"]:
        t = d["treatments"].get(r.code)
        rows.append([r.code, r.asset_code, names.get(r.asset_code, ""), r.threat_actor, r.threat_event, r.vulnerability,
                     r.scenario, ", ".join(r.cia_affected), r.likelihood, r.impact, r.score, r.level, r.evaluation,
                     t.option if t else "", t.residual_score if t else "", t.residual_level if t else "",
                     t.risk_owner if t else "", r.validation_status, evidence_ref(d, r.evidence_fact_ids)])
    _sheet(wb, "Risk Register",
           ["Risk ID", "Asset ID", "Asset", "Threat actor", "Threat event", "Vulnerability", "Scenario", "CIA",
            "Likelihood", "Impact", "Score", "Level", "Evaluation", "Treatment", "Residual score", "Residual level",
            "Risk owner", "Validation", "Evidence"], rows,
           [9, 8, 22, 16, 22, 28, 45, 7, 10, 8, 7, 10, 30, 11, 10, 11, 18, 11, 30], level_cols=(11, 15), levels=levels)

    rows = []
    for r in d["risks"]:
        t = d["treatments"].get(r.code)
        if not t:
            continue
        rows.append([r.code, r.level, t.option, "\n".join(f"{c['ref']} {c['title']}" for c in t.controls),
                     t.action_summary, t.risk_owner, t.action_owner, t.priority, t.deadline_days or "",
                     t.residual_likelihood, t.residual_impact, t.residual_score, t.residual_level,
                     "; ".join(t.secondary_risks), t.status, t.validation_status, "; ".join(t.warnings or [])])
    _sheet(wb, "Treatment Plan",
           ["Risk ID", "Level", "Option", "Controls (Annex A)", "Action", "Risk owner", "Action owner", "Priority",
            "Deadline (days)", "Res. L", "Res. I", "Res. score", "Res. level", "Secondary risks", "Status",
            "Validation", "Warnings"], rows,
           [9, 10, 9, 34, 40, 18, 18, 8, 10, 7, 7, 9, 10, 30, 10, 11, 30], level_cols=(1, 12), levels=levels)

    _sheet(wb, "Assets", ["Asset ID", "Asset", "Category", "Criticality", "C", "I", "A", "Justification"],
           [[x.code, x.name, x.category, x.criticality, x.confidentiality, x.integrity, x.availability, x.justification]
            for x in d["assets"]], [8, 30, 14, 11, 8, 8, 8, 60])

    facts = [f for f in d["facts"].values()]
    _sheet(wb, "Evidence", ["Fact", "Type", "Description", "Quote", "Document", "Page", "Confidence",
                            "Evidence valid", "Match %", "Duplicate of", "Status"],
           [[f"F{f.id}", f.type, f.description, f.quote, f.document, f.page, f.confidence,
             "yes" if f.evidence_valid else "NO", f.match_score, f"F{f.duplicate_of}" if f.duplicate_of else "", f.status]
            for f in facts], [7, 10, 40, 50, 22, 6, 11, 9, 8, 10, 10])

    cfg = d["config"]
    crit_rows = []
    prev = cfg.risk_calculation.max_score
    for lvl in cfg.risk_calculation.levels:
        rule = cfg.acceptance_criteria[lvl.level]
        crit_rows.append([lvl.level, lvl.min, prev, "Yes" if rule.acceptable else "No", rule.decision,
                          rule.deadline_days or "", rule.approval])
        prev = lvl.min - 1
    _sheet(wb, "Criteria", ["Level", "Min score", "Max score", "Acceptable", "Decision", "Deadline (days)", "Approval"],
           crit_rows, [11, 10, 10, 11, 45, 14, 20], level_cols=(0,), levels=levels)
    wb.save(str(path))
