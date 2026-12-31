"""Generate the three deliverables for an assessment."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.db.models import Assessment
from app.reports import content, register, render
from app.settings import settings

REPORT_FILES = {
    "risk_assessment_report.docx": "Cybersecurity Risk Assessment Report (Word)",
    "risk_assessment_report.pdf": "Cybersecurity Risk Assessment Report (PDF)",
    "risk_register.xlsx": "Risk Register + Treatment Plan + Evidence (Excel)",
    "risk_treatment_plan.docx": "Risk Treatment Plan (Word)",
    "risk_treatment_plan.pdf": "Risk Treatment Plan (PDF)",
}


def report_dir(assessment_id: int) -> Path:
    p = settings.STORAGE_DIR / f"assessment_{assessment_id}" / "reports"
    p.mkdir(parents=True, exist_ok=True)
    return p


def generate_reports(db: Session, a: Assessment) -> list[str]:
    data = content.collect(db, a)
    if not data["risks"]:
        raise ValueError("No risks to report: run the pipeline first")
    # Older assessments or manually skipped stages can have incomplete values even
    # when a status says "reported". Do not export misleading scores or empty plans.
    for risk in data["risks"]:
        treatment = data["treatments"].get(risk.code)
        if risk.score <= 0 or not risk.level:
            raise ValueError("Risk scoring is incomplete: run the scoring stage again")
        if not treatment or treatment.residual_score <= 0 or not treatment.residual_level:
            raise ValueError("Treatment or residual scoring is incomplete: finish the last two stages")
    out = report_dir(a.id)
    rep = content.assessment_report(data)
    plan = content.treatment_plan(data)
    render.to_docx(rep, out / "risk_assessment_report.docx")
    render.to_pdf(rep, out / "risk_assessment_report.pdf")
    render.to_docx(plan, out / "risk_treatment_plan.docx")
    render.to_pdf(plan, out / "risk_treatment_plan.pdf")
    register.to_xlsx(data, out / "risk_register.xlsx")
    return sorted(REPORT_FILES)
