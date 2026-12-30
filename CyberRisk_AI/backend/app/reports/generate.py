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
    out = report_dir(a.id)
    rep = content.assessment_report(data)
    plan = content.treatment_plan(data)
    render.to_docx(rep, out / "risk_assessment_report.docx")
    render.to_pdf(rep, out / "risk_assessment_report.pdf")
    render.to_docx(plan, out / "risk_treatment_plan.docx")
    render.to_pdf(plan, out / "risk_treatment_plan.pdf")
    register.to_xlsx(data, out / "risk_register.xlsx")
    return sorted(REPORT_FILES)
