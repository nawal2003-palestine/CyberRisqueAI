"""DEMO MODE - start the backend with the FAKE LLM used in the tests (no Ollama needed).

Only meant to try the interface with the Atlas sample case study before Ollama
works. The fake AI uses keyword rules written for that sample: do NOT use it
for real assessments.

    cd backend
    python ../scripts/run_demo_backend.py
"""
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("API_KEY", "change-me")

import uvicorn  # noqa: E402

from app.main import app  # noqa: E402
from app.pipeline import stages  # noqa: E402
from tests.fake_llm import FakeLLM  # noqa: E402

_fake = FakeLLM()
stages.make_llm = lambda db, a, config: _fake
print("*** DEMO MODE: fake AI, for the Atlas sample case study only ***")
uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT", "8000")))
