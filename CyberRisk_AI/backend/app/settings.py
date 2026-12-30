"""Application settings, read from environment variables (see .env.example)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent          # backend/
REPO_DIR = BASE_DIR.parent                                 # cyberrisk-ai/


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value not in (None, "") else default


class Settings:
    # Database: PostgreSQL in Docker, SQLite allowed for local tests.
    DATABASE_URL = _env("DATABASE_URL", f"sqlite:///{REPO_DIR / 'data' / 'cyberrisk.db'}")

    # Ollama (runs natively on the host machine by default).
    OLLAMA_URL = _env("OLLAMA_URL", "http://127.0.0.1:11434")
    OLLAMA_MODEL = _env("OLLAMA_MODEL", "qwen2.5:3b")
    OLLAMA_NUM_CTX = int(_env("OLLAMA_NUM_CTX", "8192"))
    OLLAMA_TIMEOUT = float(_env("OLLAMA_TIMEOUT", "1800"))
    # Keep the model loaded between calls (avoids reloading it for every stage).
    OLLAMA_KEEP_ALIVE = _env("OLLAMA_KEEP_ALIVE", "30m")
    # Maximum length of one AI answer (tokens). Stops a small model that repeats itself endlessly,
    # which would otherwise run until the timeout on a CPU.
    OLLAMA_NUM_PREDICT = int(_env("OLLAMA_NUM_PREDICT", "2500"))

    # Files
    CONFIG_DIR = Path(_env("CONFIG_DIR", str(REPO_DIR / "config")))
    STORAGE_DIR = Path(_env("STORAGE_DIR", str(REPO_DIR / "data" / "storage")))

    # Security: every API call must carry this key in the X-API-Key header.
    API_KEY = _env("API_KEY", "change-me")

    # Limits
    MAX_UPLOAD_MB = int(_env("MAX_UPLOAD_MB", "25"))
    OCR_LANG = _env("OCR_LANG", "eng+fra")


settings = Settings()

APP_VERSION = "1.0.0"
