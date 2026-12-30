"""Unit tests: configuration, risk engine, parsing, chunking, evidence, consolidation."""
import pytest

from app.engine.risk_engine import RiskEngine
from app.ingestion.chunker import chunk_pages
from app.ingestion.parser import DocumentError, parse_document, validate_upload
from app.schemas.config_schema import load_config_from_text
from app.validation.consolidation import build_inventory, deduplicate, match_asset, same_asset
from app.validation.evidence import verify_quote
from tests.conftest import CASE_DOCX, CASE_PDF


# ---------------------------------------------------------------- config
def test_default_config_is_valid(config_text):
    cfg = load_config_from_text(config_text)
    assert cfg.likelihood_max == 5 and cfg.impact_max == 5
    assert [l.level for l in cfg.risk_calculation.levels] == ["Critical", "High", "Moderate", "Low"]


def test_config_rejects_unordered_levels(config_text):
    bad = config_text.replace("{level: \"High\",     min: 10}", "{level: \"High\",     min: 20}")
    with pytest.raises(Exception):
        load_config_from_text(bad)


def test_config_rejects_missing_acceptance(config_text):
    bad = config_text.replace("  Low:      {acceptable: true", "  Lowx:      {acceptable: true")
    with pytest.raises(Exception, match="acceptance"):
        load_config_from_text(bad)


# ---------------------------------------------------------------- engine
@pytest.fixture
def engine(config_text):
    return RiskEngine(load_config_from_text(config_text))


@pytest.mark.parametrize("l,i,score,level", [(4, 5, 20, "Critical"), (3, 5, 15, "High"), (2, 5, 10, "High"),
                                              (3, 3, 9, "Moderate"), (1, 5, 5, "Moderate"), (2, 2, 4, "Low"), (1, 1, 1, "Low")])
def test_score_and_level(engine, l, i, score, level):
    r = engine.evaluate(l, i)
    assert (r.score, r.level) == (score, level)


def test_acceptance(engine):
    assert engine.evaluate(4, 5).acceptable is False
    assert engine.evaluate(4, 5).deadline_days == 30
    assert engine.evaluate(1, 2).acceptable is True


def test_out_of_scale_rejected(engine):
    with pytest.raises(ValueError):
        engine.score(6, 2)
    assert engine.clamp_likelihood(9) == 5 and engine.clamp_impact(0) == 1


def test_residual_never_higher_than_initial(engine):
    l, i, warnings = engine.residual(3, 4, 5, 5)
    assert (l, i) == (3, 4) and len(warnings) == 2


def test_threshold_change_in_config_changes_level(config_text):
    cfg = load_config_from_text(config_text.replace("{level: \"Critical\", min: 17}", "{level: \"Critical\", min: 15}"))
    assert RiskEngine(cfg).evaluate(3, 5).level == "Critical"


# ---------------------------------------------------------------- ingestion
def test_parse_pdf_pages():
    doc = parse_document(CASE_PDF.read_bytes(), CASE_PDF.name)
    assert len(doc.pages) == 3
    assert "Multi-factor authentication is not implemented" in doc.pages[1].text


def test_parse_docx():
    doc = parse_document(CASE_DOCX.read_bytes(), CASE_DOCX.name)
    assert doc.pages and "SRV-01" in "\n".join(p.text for p in doc.pages)


def test_upload_validation():
    with pytest.raises(DocumentError):
        validate_upload("a.exe", b"MZ...", 10)
    with pytest.raises(DocumentError):
        validate_upload("fake.pdf", b"PK\x03\x04 not a pdf", 10)
    assert validate_upload("ok.pdf", b"%PDF-1.7 ...", 10) == "pdf"


def test_chunks_keep_pages_and_cover_all_text():
    pages = [(1, "A" * 3000), (2, "B " * 2000), (3, "end of document")]
    chunks = chunk_pages(pages, max_tokens=500, overlap_tokens=20)
    assert chunks[0].page_start == 1 and chunks[-1].page_end == 3
    assert "end of document" in chunks[-1].text
    assert all(c.tokens <= 520 for c in chunks)
    assert "[Page 2]" in "".join(c.text for c in chunks)


# ---------------------------------------------------------------- evidence
def test_quote_verification():
    pages = {1: "The company uses a firewall.", 2: "Multi-factor authentication is not implemented for VPN access."}
    ok, score, page = verify_quote("Multi-factor authentication is not implemented", pages, claimed_page=1)
    assert ok and page == 2
    ok, score, _ = verify_quote("All data is encrypted with AES-256 in an HSM.", pages, claimed_page=1)
    assert not ok


# ---------------------------------------------------------------- consolidation
def test_asset_matching():
    assert same_asset("SRV-01 core banking server", "SRV-01 Core Banking Server")
    inv = build_inventory([{"id": 1, "description": "x", "related_asset": "Employee database", "asset_category": "Data"},
                           {"id": 2, "description": "y", "related_asset": "The employee database", "asset_category": ""},
                           {"id": 3, "description": "z", "related_asset": "Email server", "asset_category": ""}])
    assert len(inv) == 2 and inv[0]["fact_ids"] == [1, 2]
    assert match_asset("employee database", inv) == "A01"


def test_deduplicate():
    facts = [{"id": 1, "type": "weakness", "description": "No MFA", "quote": "MFA is not implemented."},
             {"id": 2, "type": "weakness", "description": "MFA missing", "quote": "MFA is not implemented."},
             {"id": 3, "type": "control", "description": "Firewall", "quote": "A firewall protects the network."}]
    assert deduplicate(facts) == {2: 1}


# ---------------------------------------------------------------- control hints
def test_control_hints(config_text):
    cfg = load_config_from_text(config_text)
    refs = cfg.treatment.hints_for("Credential theft by phishing because MFA is not implemented")
    assert "6.3" in refs and "8.5" in refs
    assert cfg.treatment.hints_for("nothing relevant here") == []


def test_control_ref_parsing_accepts_titles():
    import re
    for raw, exp in [("5.12 Classification of information", "5.12"), ("A.8.9", "8.9"),
                     ("8.10 Information deletion", "8.10"), ("A.05.17", "5.17")]:
        m = re.search(r"(\d{1,2})\.(\d{1,2})", raw)
        assert f"{int(m.group(1))}.{int(m.group(2))}" == exp
