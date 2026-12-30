import os
import sys
import tempfile
from pathlib import Path

# Configure an isolated environment BEFORE importing the application.
_tmp = Path(tempfile.mkdtemp(prefix="cyberrisk_test_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp / 'test.db'}")
os.environ["STORAGE_DIR"] = str(_tmp / "storage")
os.environ["API_KEY"] = "test-key"
os.environ["CONFIG_DIR"] = str(Path(__file__).resolve().parents[2] / "config")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
CASE_PDF = Path(__file__).parent / "fixtures" / "atlas_microfinance_case_study.pdf"
CASE_DOCX = Path(__file__).parent / "fixtures" / "atlas_microfinance_case_study.docx"


@pytest.fixture(scope="session")
def config_text():
    return (REPO / "config" / "assessment_config.yaml").read_text()


@pytest.fixture(scope="session", autouse=True)
def db_init():
    from app.db.database import init_db
    init_db()
