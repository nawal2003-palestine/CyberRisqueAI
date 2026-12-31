"""REST API used by Streamlit (interface) and n8n (orchestration)."""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.database import SessionLocal, get_session
from app.db.models import Assessment, Asset, AuditLog, Document, Fact, LLMCall, Risk, Treatment
from app.engine.risk_engine import RiskEngine
from app.ingestion.parser import DocumentError, sha256_bytes, validate_upload
from app.llm.client import OllamaClient
from app.pipeline import stages
from app.reports.generate import REPORT_FILES, generate_reports, report_dir
from app.schemas.config_schema import load_catalogue, load_config_from_text
from app.settings import APP_VERSION, settings

log = logging.getLogger(__name__)
_running: set[int] = set()
_lock = threading.Lock()


def require_key(x_api_key: str = Header(default="")):
    if x_api_key != settings.API_KEY:
        raise HTTPException(401, "Invalid or missing X-API-Key header")


router = APIRouter(prefix="/api", dependencies=[Depends(require_key)])


def _get(db: Session, assessment_id: int) -> Assessment:
    a = db.get(Assessment, assessment_id)
    if not a:
        raise HTTPException(404, f"Assessment {assessment_id} not found")
    return a


def _row(obj) -> dict:
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns}


def _default_texts() -> tuple[str, str]:
    return ((settings.CONFIG_DIR / "assessment_config.yaml").read_text(encoding="utf-8"),
            (settings.CONFIG_DIR / "analyst_instructions.md").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ system
@router.get("/system")
def system_status():
    ollama = OllamaClient(settings.OLLAMA_URL, settings.OLLAMA_MODEL).health()
    return {"version": APP_VERSION, "ollama_url": settings.OLLAMA_URL, "model": settings.OLLAMA_MODEL, "num_ctx": settings.OLLAMA_NUM_CTX,
            "ollama": ollama, "ocr": _ocr_ok()}


def _ocr_ok() -> bool:
    from app.ingestion.analysis import ocr_available
    return ocr_available()


@router.get("/config/default")
def default_config():
    cfg, ins = _default_texts()
    return {"config_yaml": cfg, "instructions": ins}


class ConfigText(BaseModel):
    config_yaml: str


@router.post("/config/validate")
def validate_config(body: ConfigText):
    try:
        cfg = load_config_from_text(body.config_yaml)
        return {"valid": True, "levels": [l.level for l in cfg.risk_calculation.levels]}
    except (ValidationError, ValueError) as exc:
        return {"valid": False, "error": str(exc)}


# ------------------------------------------------------------------ assessments
@router.post("/assessments")
def create_assessment(name: str = Form(...), config_yaml: Optional[str] = Form(None),
                      instructions: Optional[str] = Form(None), db: Session = Depends(get_session)):
    default_cfg, default_ins = _default_texts()
    config_yaml = config_yaml or default_cfg
    try:
        load_config_from_text(config_yaml)
    except (ValidationError, ValueError) as exc:
        raise HTTPException(422, f"Invalid assessment configuration: {exc}")
    a = Assessment(name=name.strip()[:200], config_yaml=config_yaml, instructions=instructions or default_ins,
                   model=settings.OLLAMA_MODEL)
    db.add(a)
    db.commit()
    return {"id": a.id, "name": a.name, "status": a.status}


@router.get("/assessments")
def list_assessments(db: Session = Depends(get_session)):
    rows = db.scalars(select(Assessment).order_by(Assessment.id.desc()))
    return [{"id": a.id, "name": a.name, "status": a.status, "current_stage": a.current_stage,
             "created_at": a.created_at, "organisation": (a.context or {}).get("organisation_name", "")} for a in rows]


@router.get("/assessments/{assessment_id}")
def get_assessment(assessment_id: int, db: Session = Depends(get_session)):
    a = _get(db, assessment_id)
    count = lambda M: db.scalar(select(func.count()).select_from(M).where(M.assessment_id == a.id))
    calls = list(db.scalars(select(LLMCall).where(LLMCall.assessment_id == a.id)))
    return {"id": a.id, "name": a.name, "status": a.status, "current_stage": a.current_stage, "error": a.error,
            "model": a.model, "context": a.context, "information_gaps": a.information_gaps,
            "running": a.id in _running, "stages": stages.STAGES,
            "documents": [{"id": d.id, "filename": d.filename, "type": d.file_type, "pages": d.page_count,
                           "ocr_pages": d.ocr_pages, "sha256": d.sha256} for d in a.documents],
            "counts": {"facts": count(Fact), "assets": count(Asset), "risks": count(Risk), "treatments": count(Treatment)},
            "llm": {"calls": len(calls), "failed": sum(1 for c in calls if not c.success),
                    "seconds": round(sum(c.duration_s for c in calls), 1)},
            "config_yaml": a.config_yaml, "instructions": a.instructions}


@router.delete("/assessments/{assessment_id}")
def delete_assessment(assessment_id: int, db: Session = Depends(get_session)):
    a = _get(db, assessment_id)
    db.delete(a)
    db.commit()
    return {"deleted": assessment_id}


@router.post("/documents/check")
async def check_uploaded_document(file: UploadFile = File(...)):
    """Checks a document before an assessment: readability, scanned pages, language, size, duration."""
    from app.ingestion.analysis import check_document
    data = await file.read()
    try:
        validate_upload(file.filename or "", data, settings.MAX_UPLOAD_MB)
    except DocumentError as exc:
        return {"readable": False, "error": str(exc), "warnings": []}
    return check_document(data, file.filename or "document", settings.OCR_LANG)


@router.post("/assessments/{assessment_id}/documents")
async def upload_document(assessment_id: int, file: UploadFile = File(...), db: Session = Depends(get_session)):
    a = _get(db, assessment_id)
    data = await file.read()
    try:
        ftype = validate_upload(file.filename or "", data, settings.MAX_UPLOAD_MB)
    except DocumentError as exc:
        raise HTTPException(422, str(exc))
    safe_name = Path(file.filename).name.replace(" ", "_")
    folder = settings.STORAGE_DIR / f"assessment_{a.id}" / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    digest = sha256_bytes(data)
    if any(d.sha256 == digest for d in a.documents):
        raise HTTPException(409, "This document was already uploaded")
    path = folder / f"{digest[:12]}_{safe_name}"
    path.write_bytes(data)
    d = Document(assessment_id=a.id, filename=safe_name, file_type=ftype, path=str(path), sha256=digest)
    db.add(d)
    db.commit()
    return {"id": d.id, "filename": d.filename, "sha256": digest}


# ------------------------------------------------------------------ pipeline
def _mark_running(aid: int):
    with _lock:
        if aid in _running:
            raise HTTPException(409, "A stage is already running for this assessment")
        _running.add(aid)


@router.post("/assessments/{assessment_id}/stages/{stage}")
def run_stage(assessment_id: int, stage: str, reset: bool = False, db: Session = Depends(get_session)):
    """Run ONE stage synchronously (used by n8n). reset=true clears previous results of this stage."""
    a = _get(db, assessment_id)
    if stage not in stages.STAGES:
        raise HTTPException(404, f"Unknown stage. Stages: {stages.STAGES}")
    _mark_running(a.id)
    try:
        if reset:
            stages.clear_from(db, a, stage)
        result = stages.run_stage(db, a, stage)
        return {"assessment_id": a.id, "stage": stage, "status": a.status, "result": result}
    except stages.StageError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        log.exception("Stage %s failed", stage)
        raise HTTPException(500, f"Stage '{stage}' failed: {exc}")
    finally:
        _running.discard(a.id)


def _background_run(aid: int, start: str):
    db = SessionLocal()
    try:
        a = db.get(Assessment, aid)
        stages.run_all(db, a, start=start)
    except Exception:
        log.exception("Pipeline failed for assessment %s", aid)
    finally:
        _running.discard(aid)
        db.close()


@router.post("/assessments/{assessment_id}/run")
def run_pipeline(assessment_id: int, background: BackgroundTasks, start: str = "ingest",
                 db: Session = Depends(get_session)):
    """Run all stages in the background (mode without n8n)."""
    a = _get(db, assessment_id)
    if not a.documents:
        raise HTTPException(400, "Upload at least one document first")
    if start not in stages.STAGES:
        raise HTTPException(404, "Unknown start stage")
    _mark_running(a.id)
    a.status, a.error = "queued", ""
    db.commit()
    background.add_task(_background_run, a.id, start)
    return {"assessment_id": a.id, "status": "queued"}


# ------------------------------------------------------------------ results
@router.get("/assessments/{assessment_id}/facts")
def list_facts(assessment_id: int, db: Session = Depends(get_session)):
    _get(db, assessment_id)
    return [_row(f) for f in db.scalars(select(Fact).where(Fact.assessment_id == assessment_id).order_by(Fact.id))]


@router.get("/assessments/{assessment_id}/assets")
def list_assets(assessment_id: int, db: Session = Depends(get_session)):
    _get(db, assessment_id)
    return [_row(x) for x in db.scalars(select(Asset).where(Asset.assessment_id == assessment_id).order_by(Asset.code))]


@router.get("/assessments/{assessment_id}/risks")
def list_risks(assessment_id: int, db: Session = Depends(get_session)):
    _get(db, assessment_id)
    rows = db.scalars(select(Risk).where(Risk.assessment_id == assessment_id).order_by(Risk.score.desc(), Risk.code))
    return [_row(r) for r in rows]


@router.get("/assessments/{assessment_id}/treatments")
def list_treatments(assessment_id: int, db: Session = Depends(get_session)):
    _get(db, assessment_id)
    return [_row(t) for t in db.scalars(select(Treatment).where(Treatment.assessment_id == assessment_id).order_by(Treatment.risk_code))]


@router.get("/assessments/{assessment_id}/audit")
def list_audit(assessment_id: int, db: Session = Depends(get_session)):
    rows = db.scalars(select(AuditLog).where(AuditLog.assessment_id == assessment_id).order_by(AuditLog.id.desc()))
    return [_row(x) for x in rows]


@router.get("/assessments/{assessment_id}/llm-calls")
def list_llm_calls(assessment_id: int, db: Session = Depends(get_session)):
    rows = db.scalars(select(LLMCall).where(LLMCall.assessment_id == assessment_id).order_by(LLMCall.id))
    return [_row(x) for x in rows]


@router.get("/catalogue")
def catalogue():
    cfg, _ = _default_texts()
    return load_catalogue(settings.CONFIG_DIR, load_config_from_text(cfg).treatment.control_catalogue)


# ------------------------------------------------------------------ human validation
class FactUpdate(BaseModel):
    status: str


class RiskUpdate(BaseModel):
    likelihood: Optional[int] = None
    impact: Optional[int] = None
    likelihood_justification: Optional[str] = None
    impact_justification: Optional[str] = None
    scenario: Optional[str] = None
    validation_status: Optional[str] = None
    analyst_comment: Optional[str] = None


class TreatmentUpdate(BaseModel):
    option: Optional[str] = None
    control_refs: Optional[list[str]] = None
    action_summary: Optional[str] = None
    residual_likelihood: Optional[int] = None
    residual_impact: Optional[int] = None
    risk_owner: Optional[str] = None
    action_owner: Optional[str] = None
    status: Optional[str] = None
    validation_status: Optional[str] = None


VALIDATION_VALUES = {"pending", "validated", "rejected"}
TREATMENT_STATUS = {"Proposed", "Approved", "In progress", "Implemented", "Verified"}


def _apply(db, aid, entity, obj, changes: dict, actor: str):
    for field, new in changes.items():
        old = getattr(obj, field)
        if old != new:
            stages.audit(db, aid, entity, obj.id, field, old, new, actor)
            setattr(obj, field, new)


def _recompute_treatment(db, a, risk: Risk, t: Optional[Treatment]):
    if not t:
        return
    engine = RiskEngine(stages.get_config(a))
    l, i, warnings = engine.residual(risk.likelihood, risk.impact, t.residual_likelihood, t.residual_impact)
    res = engine.evaluate(l, i)
    t.residual_likelihood, t.residual_impact, t.residual_score, t.residual_level = l, i, res.score, res.level
    t.priority = engine.priority(risk.level)
    t.deadline_days = stages.get_config(a).acceptance_criteria[risk.level].deadline_days
    t.warnings = [w for w in (t.warnings or []) if not w.startswith("Residual")] + warnings


@router.patch("/facts/{fact_id}")
def update_fact(fact_id: int, body: FactUpdate, x_user: str = Header(default="analyst"), db: Session = Depends(get_session)):
    f = db.get(Fact, fact_id)
    if not f:
        raise HTTPException(404, "Fact not found")
    if body.status not in {"pending", "accepted", "rejected"}:
        raise HTTPException(422, "status must be pending, accepted or rejected")
    _apply(db, f.assessment_id, "fact", f, {"status": body.status}, x_user)
    db.commit()
    return _row(f)


@router.patch("/risks/{risk_id}")
def update_risk(risk_id: int, body: RiskUpdate, x_user: str = Header(default="analyst"), db: Session = Depends(get_session)):
    r = db.get(Risk, risk_id)
    if not r:
        raise HTTPException(404, "Risk not found")
    a = db.get(Assessment, r.assessment_id)
    engine = RiskEngine(stages.get_config(a))
    changes = body.model_dump(exclude_none=True)
    if "validation_status" in changes and changes["validation_status"] not in VALIDATION_VALUES:
        raise HTTPException(422, f"validation_status must be one of {VALIDATION_VALUES}")
    l, i = changes.get("likelihood", r.likelihood), changes.get("impact", r.impact)
    if not engine.is_valid(l, i):
        raise HTTPException(422, "Likelihood or impact outside the configured scales")
    _apply(db, a.id, "risk", r, changes, x_user)
    stages.score_risk(engine, r)                       # always recomputed by the engine
    t = db.scalar(select(Treatment).where(Treatment.assessment_id == a.id, Treatment.risk_code == r.code))
    _recompute_treatment(db, a, r, t)
    db.commit()
    return _row(r)


@router.patch("/treatments/{treatment_id}")
def update_treatment(treatment_id: int, body: TreatmentUpdate, x_user: str = Header(default="analyst"),
                     db: Session = Depends(get_session)):
    t = db.get(Treatment, treatment_id)
    if not t:
        raise HTTPException(404, "Treatment not found")
    a = db.get(Assessment, t.assessment_id)
    config = stages.get_config(a)
    changes = body.model_dump(exclude_none=True)
    if "option" in changes and changes["option"] not in config.treatment.options:
        raise HTTPException(422, f"option must be one of {config.treatment.options}")
    if "status" in changes and changes["status"] not in TREATMENT_STATUS:
        raise HTTPException(422, f"status must be one of {TREATMENT_STATUS}")
    if "validation_status" in changes and changes["validation_status"] not in VALIDATION_VALUES:
        raise HTTPException(422, f"validation_status must be one of {VALIDATION_VALUES}")
    refs = changes.pop("control_refs", None)
    if refs is not None:
        cat = {c["ref"]: c["title"] for c in load_catalogue(settings.CONFIG_DIR, config.treatment.control_catalogue)}
        unknown = [x for x in refs if x not in cat]
        if unknown:
            raise HTTPException(422, f"Unknown Annex A controls: {unknown}")
        old = {c["ref"]: c for c in t.controls or []}
        changes["controls"] = [old.get(x, {"ref": x, "title": cat[x], "rationale": "Added by the analyst"}) for x in refs]
    _apply(db, a.id, "treatment", t, changes, x_user)
    r = db.scalar(select(Risk).where(Risk.assessment_id == a.id, Risk.code == t.risk_code))
    if r:
        _recompute_treatment(db, a, r, t)
    db.commit()
    return _row(t)


# ------------------------------------------------------------------ reports
@router.post("/assessments/{assessment_id}/reports")
def create_reports(assessment_id: int, db: Session = Depends(get_session)):
    a = _get(db, assessment_id)
    _mark_running(a.id)
    try:
        db.refresh(a)
        if a.status not in {"awaiting_validation", "reported"}:
            raise HTTPException(409, "Complete all analysis stages, including residual risk, before generating reports")
        try:
            files = generate_reports(db, a)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        a.status = "reported"
        db.commit()
        return {"files": files}
    finally:
        with _lock:
            _running.discard(a.id)


@router.get("/assessments/{assessment_id}/reports")
def list_reports(assessment_id: int, db: Session = Depends(get_session)):
    _get(db, assessment_id)
    folder = report_dir(assessment_id)
    return [{"file": f, "description": desc, "folder": str(folder.resolve())}
            for f, desc in REPORT_FILES.items() if (folder / f).exists()]


@router.get("/assessments/{assessment_id}/reports/{filename}")
def download_report(assessment_id: int, filename: str, db: Session = Depends(get_session)):
    _get(db, assessment_id)
    if filename not in REPORT_FILES:                  # whitelist: no path traversal
        raise HTTPException(404, "Unknown report")
    path = report_dir(assessment_id) / filename
    if not path.exists():
        raise HTTPException(404, "Report not generated yet")
    return FileResponse(path, filename=filename)
