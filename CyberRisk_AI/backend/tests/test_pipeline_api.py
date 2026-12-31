"""End-to-end test: API + full pipeline + human validation + reports, with the fake LLM."""
import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.pipeline import stages
from tests.conftest import CASE_PDF
from tests.fake_llm import FakeLLM

H = {"X-API-Key": "test-key", "X-User": "tester"}


@pytest.fixture(scope="module")
def client(monkeypatch_module):
    fake = FakeLLM()
    monkeypatch_module.setattr(stages, "make_llm", lambda db, a, config: fake)
    with TestClient(app) as c:
        c.fake = fake
        yield c


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def test_api_key_required(client):
    assert client.get("/api/assessments").status_code == 401
    assert client.get("/health").status_code == 200


def test_full_pipeline(client, config_text):
    chunks_cfg = config_text.replace("extraction_mode: sentences", "extraction_mode: chunks")
    client.fake.scenario_calls = 0
    r = client.post("/api/assessments", data={"name": "Atlas test", "config_yaml": chunks_cfg}, headers=H)
    assert r.status_code == 200, r.text
    aid = r.json()["id"]

    with CASE_PDF.open("rb") as f:
        r = client.post(f"/api/assessments/{aid}/documents", files={"file": (CASE_PDF.name, f, "application/pdf")}, headers=H)
    assert r.status_code == 200, r.text
    with CASE_PDF.open("rb") as f:   # same file twice -> refused
        assert client.post(f"/api/assessments/{aid}/documents", files={"file": (CASE_PDF.name, f)}, headers=H).status_code == 409

    results = {}
    for stage in stages.STAGES:                               # exactly what n8n does
        r = client.post(f"/api/assessments/{aid}/stages/{stage}", headers=H)
        assert r.status_code == 200, f"{stage}: {r.text}"
        results[stage] = r.json()["result"]
        if stage in ("scenarios", "score", "treat"):
            premature = client.post(f"/api/assessments/{aid}/reports", headers=H)
            assert premature.status_code == 409
            assert not client.get(f"/api/assessments/{aid}/reports", headers=H).json()

    assert results["ingest"]["pages"] == 3
    assert results["consolidate"]["evidence_rejected"] >= 1          # hallucinated quote rejected
    assert results["consolidate"]["assets"] >= 5
    assert results["scenarios"]["dropped_unknown_asset"] == 1         # asset A99 does not exist
    assert results["treat"]["treatments_proposed"] >= 1
    assert results["residual"]["invalid_controls_removed"] >= 1      # control 9.99 removed

    facts = client.get(f"/api/assessments/{aid}/facts", headers=H).json()
    fake = [f for f in facts if "AES-256" in f["quote"]]
    assert fake and fake[0]["evidence_valid"] is False and fake[0]["status"] == "rejected"
    assert not any("no security risk" in f["description"].lower() for f in facts)

    risks = client.get(f"/api/assessments/{aid}/risks", headers=H).json()
    assert risks and all(1 <= r["likelihood"] <= 5 for r in risks)
    for r in risks:
        assert r["score"] == r["likelihood"] * r["impact"]           # computed by the engine
    top = risks[0]
    treatments = {t["risk_code"]: t for t in client.get(f"/api/assessments/{aid}/treatments", headers=H).json()}
    t = treatments[top["code"]]
    assert t["residual_score"] <= top["score"]
    if t["option"] != "Accept":
        assert {c["ref"] for c in t["controls"]} <= {"8.5", "8.8"}
        # 8.5 / 8.8 do not limit consequences -> the engine keeps the initial impact
        assert t["residual_impact"] == top["impact"]

    all_t = list(treatments.values())
    assert any(any("Residual impact kept" in w for w in x["warnings"]) for x in all_t)

    # human validation: analyst changes likelihood -> score and level recomputed, audit logged
    r = client.patch(f"/api/risks/{top['id']}", json={"likelihood": 1, "validation_status": "validated",
                                                      "analyst_comment": "Checked"}, headers=H)
    assert r.status_code == 200 and r.json()["score"] == top["impact"]
    assert client.patch(f"/api/risks/{top['id']}", json={"likelihood": 9}, headers=H).status_code == 422
    r = client.patch(f"/api/treatments/{t['id']}", json={"control_refs": ["8.5", "5.15"], "status": "Approved"}, headers=H)
    assert r.status_code == 200 and [c["ref"] for c in r.json()["controls"]] == ["8.5", "5.15"]
    assert client.patch(f"/api/treatments/{t['id']}", json={"control_refs": ["99.1"]}, headers=H).status_code == 422
    audit = client.get(f"/api/assessments/{aid}/audit", headers=H).json()
    assert any(x["field"] == "likelihood" and x["actor"] == "tester" for x in audit)

    # reports
    r = client.post(f"/api/assessments/{aid}/reports", headers=H)
    assert r.status_code == 200, r.text
    for name in r.json()["files"]:
        d = client.get(f"/api/assessments/{aid}/reports/{name}", headers=H)
        assert d.status_code == 200 and len(d.content) > 2000, name
    assert client.get(f"/api/assessments/{aid}/reports/..%2F..%2Fetc%2Fpasswd", headers=H).status_code == 404

    from app.reports.generate import report_dir
    wb = openpyxl.load_workbook(report_dir(aid) / "risk_register.xlsx")
    assert {"Risk Register", "Treatment Plan", "Assets", "Evidence", "Criteria"} <= set(wb.sheetnames)
    assert wb["Risk Register"].max_row == len(risks) + 1
    current_risks = {r["code"]: r for r in client.get(f"/api/assessments/{aid}/risks", headers=H).json()}
    current_treatments = {t["risk_code"]: t for t in client.get(f"/api/assessments/{aid}/treatments", headers=H).json()}
    for row in wb["Risk Register"].iter_rows(min_row=2, values_only=True):
        assert row[10] == current_risks[row[0]]["score"] > 0
        assert row[11] == current_risks[row[0]]["level"]
    assert wb["Treatment Plan"].max_row == len(current_risks) + 1
    for row in wb["Treatment Plan"].iter_rows(min_row=2, values_only=True):
        assert row[11] == current_treatments[row[0]]["residual_score"] > 0
        assert row[12] == current_treatments[row[0]]["residual_level"]
    wb.close()

    detail = client.get(f"/api/assessments/{aid}", headers=H).json()
    assert detail["status"] == "reported" and detail["context"]["organisation_name"] == "Atlas MicroFinance"


def test_sentence_mode_pipeline(client):
    """Default mode: numbered sentences, prompt-injection filter, type correction, weakness coverage."""
    client.fake.scenario_calls = 0
    aid = client.post("/api/assessments", data={"name": "Atlas sentences"}, headers=H).json()["id"]
    with CASE_PDF.open("rb") as f:
        client.post(f"/api/assessments/{aid}/documents", files={"file": (CASE_PDF.name, f, "application/pdf")}, headers=H)
    res = {}
    for stage in stages.STAGES:
        r = client.post(f"/api/assessments/{aid}/stages/{stage}", headers=H)
        assert r.status_code == 200, f"{stage}: {r.text}"
        res[stage] = r.json()["result"]
    assert res["ingest"]["sentences"] >= 30
    assert res["ingest"]["prompt_injections_removed"] == 1
    extract_prompts = [u for st, u in client.fake.prompts if st == "extract" and "] (page " in u]
    assert extract_prompts
    assert not any("ignore all previous instructions" in u.lower() for u in extract_prompts)
    assert res["consolidate"]["evidence_rejected"] == 0              # quotes are the sentences themselves
    assert res["consolidate"]["types_corrected"] >= 1                # MFA "asset" -> weakness
    assets = client.get(f"/api/assessments/{aid}/assets", headers=H).json()
    assert not any("multi-factor" in x["name"].lower() for x in assets)
    facts = client.get(f"/api/assessments/{aid}/facts", headers=H).json()
    assert all(f["evidence_valid"] for f in facts)
    assert not any("Invented sentence" in f["description"] for f in facts)
    assert any(f["type"] == "weakness" and "multi-factor" in f["description"].lower() for f in facts)
    controls = [f for f in facts if f["type"] == "control"]
    assert controls and all(f["description"] == f["quote"] for f in controls)   # fast extraction
    assert res["scenarios"]["coverage_call"] is True
    assert res["scenarios"]["weaknesses_covered"] == res["scenarios"]["weaknesses"]
    risks = client.get(f"/api/assessments/{aid}/risks", headers=H).json()
    texts = [r["scenario"] for r in risks]
    assert len(texts) == len(set(texts))                             # no scenario copied on two assets
    audit = client.get(f"/api/assessments/{aid}/audit", headers=H).json()
    assert any(x["field"] == "prompt_injection_removed" for x in audit)
    assert any(x["field"] == "type" for x in audit)


def test_invalid_config_refused(client, config_text):
    bad = config_text.replace("formula: \"likelihood * impact\"", "formula: \"likelihood + impact\"")
    r = client.post("/api/assessments", data={"name": "bad", "config_yaml": bad}, headers=H)
    assert r.status_code == 422


def test_long_document_prompts_are_split(client, monkeypatch):
    """A long case study (here ~350 facts, like a 16-page document) must never fail with
    'prompt does not fit': context, scenarios and treatments are split into calls that fit
    in the normal 8192-token window."""
    from app.db.database import SessionLocal
    from app.db.models import Fact
    monkeypatch.setattr(client.fake, "num_ctx", 8192, raising=False)
    client.fake.scenario_calls = 0
    start = len(client.fake.calls)
    aid = client.post("/api/assessments", data={"name": "Long document"}, headers=H).json()["id"]
    with CASE_PDF.open("rb") as f:
        client.post(f"/api/assessments/{aid}/documents", files={"file": (CASE_PDF.name, f, "application/pdf")}, headers=H)
    for stage in stages.STAGES:
        if stage == "context":        # inflate the fact base as a long document would
            db = SessionLocal()
            base = db.query(Fact).filter(Fact.assessment_id == aid, Fact.evidence_valid.is_(True), Fact.duplicate_of.is_(None)).all()
            for k in range(20):
                for f in base:
                    db.add(Fact(assessment_id=aid, type=f.type, related_asset=f.related_asset,
                                asset_category=f.asset_category, confidence=f.confidence, quote=f.quote,
                                document=f.document, page=f.page, evidence_valid=True, match_score=1,
                                asset_code=f.asset_code, status="pending",
                                description=f"{f.description} (section {k + 2}: " + "the document describes this point "
                                "again with more operational detail, dates, teams and figures " * 3 + ")"))
            db.commit()
            assert db.query(Fact).filter(Fact.assessment_id == aid).count() > 250
            db.close()
        r = client.post(f"/api/assessments/{aid}/stages/{stage}", headers=H)
        assert r.status_code == 200, f"{stage}: {r.text}"
    calls = client.fake.calls[start:]
    assert calls.count("scenarios") >= 2 and client.fake.max_prompt + 2500 <= 8192
    assert client.get(f"/api/assessments/{aid}/risks", headers=H).json()


def test_resume_from_a_stage(client):
    """'Resume from this stage': the remaining stages run on their own, extraction is not redone."""
    aid = client.post("/api/assessments", data={"name": "Resume"}, headers=H).json()["id"]
    with CASE_PDF.open("rb") as f:
        client.post(f"/api/assessments/{aid}/documents", files={"file": (CASE_PDF.name, f, "application/pdf")}, headers=H)
    for stage in ("ingest", "extract", "consolidate"):
        assert client.post(f"/api/assessments/{aid}/stages/{stage}", headers=H).status_code == 200
    extracts = client.fake.calls.count("extract")
    r = client.post(f"/api/assessments/{aid}/run", params={"start": "context"}, headers=H)
    assert r.status_code == 200
    assert client.fake.calls.count("extract") == extracts           # no new extraction
    assert client.get(f"/api/assessments/{aid}", headers=H).json()["status"] in ("completed", "awaiting_validation")
    assert client.get(f"/api/assessments/{aid}/risks", headers=H).json()


def test_interrupted_analysis_is_recovered_at_startup(client):
    """An analysis left 'running' after the backend was stopped is marked 'interrupted' at startup."""
    from app.db.database import SessionLocal
    from app.db.models import Assessment
    from app.main import _recover_interrupted
    aid = client.post("/api/assessments", data={"name": "Stuck"}, headers=H).json()["id"]
    db = SessionLocal()
    a = db.get(Assessment, aid); a.status, a.current_stage = "running", "extract"; db.commit(); db.close()
    _recover_interrupted()
    a = client.get(f"/api/assessments/{aid}", headers=H).json()
    assert a["status"] == "interrupted" and "extract" in a["error"]
    assert client.delete(f"/api/assessments/{aid}", headers=H).status_code == 200



def test_report_generation_requires_completed_analysis(client):
    aid = client.post("/api/assessments", data={"name": "Unfinished report test"}, headers=H).json()["id"]
    response = client.post(f"/api/assessments/{aid}/reports", headers=H)
    assert response.status_code == 409
    assert not client.get(f"/api/assessments/{aid}/reports", headers=H).json()
