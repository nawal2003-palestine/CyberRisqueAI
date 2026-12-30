"""CyberRisk AI - backend entry point.  Run: uvicorn app.main:app --reload"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import router
from app.db.database import init_db
from app.settings import APP_VERSION, settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _recover_interrupted():
    """An analysis still marked 'running' when the backend starts was interrupted (backend closed,
    Ctrl+C, PC restarted): it is marked 'interrupted' so that it can be resumed or deleted."""
    from app.db.database import SessionLocal
    from app.db.models import Assessment
    db = SessionLocal()
    try:
        n = 0
        for a in db.query(Assessment).filter(Assessment.status.in_(("running", "queued"))):
            a.status = "interrupted"
            a.error = (f"Analysis interrupted during stage '{a.current_stage}' (the backend was stopped). "
                       "Use 'Resume from this stage' to continue, or delete the assessment.")
            n += 1
        db.commit()
        if n:
            logging.info("%s interrupted assessment(s) marked 'interrupted'", n)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    init_db()
    _recover_interrupted()
    if settings.API_KEY in ("change-me", "change-me-to-a-long-random-string") or len(settings.API_KEY) < 12:
        logging.warning("API_KEY is weak or the default value: set a long random API_KEY in the .env file")
    logging.info("CyberRisk AI backend %s - model %s at %s", APP_VERSION, settings.OLLAMA_MODEL, settings.OLLAMA_URL)
    yield


app = FastAPI(title="CyberRisk AI API", version=APP_VERSION, lifespan=lifespan,
              description="AI-powered cybersecurity risk management (local LLM through Ollama)")


@app.get("/health")
def health():
    return {"status": "ok", "version": APP_VERSION}


app.include_router(router)
