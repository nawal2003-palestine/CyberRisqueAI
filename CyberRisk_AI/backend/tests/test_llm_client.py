"""Tests of the Ollama client with a simulated Ollama server (no real model needed)."""
import json

import httpx
import pytest

from app.llm.client import ContextTooLongError, LLMError, OllamaClient
from app.schemas.llm_schemas import FactExtraction, ScenarioAnalysis, TreatmentAnalysis, inline_schema


class FakeResponse:
    def __init__(self, content, status=200):
        self.status_code, self._content = status, content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("error", request=None, response=None)

    def json(self):
        return {"message": {"content": self._content}}


def test_schemas_have_no_refs():
    for model in (FactExtraction, ScenarioAnalysis, TreatmentAnalysis):
        assert "$ref" not in json.dumps(inline_schema(model))


def test_request_format_and_retry(monkeypatch):
    sent = []
    answers = iter(['{"facts": [{"type": "asset"}]}',                       # invalid: missing fields
                    json.dumps({"facts": [{"type": "weakness", "description": "No MFA", "related_asset": "VPN",
                                           "asset_category": None, "confidence": "confirmed",
                                           "quote": "MFA is not implemented.", "page": 2}]})])

    def fake_post(url, json=None, timeout=None):
        sent.append((url, json))
        return FakeResponse(next(answers))

    monkeypatch.setattr(httpx, "post", fake_post)
    calls = []
    c = OllamaClient("http://ollama:11434", "qwen2.5:7b", num_ctx=8192, on_call=calls.append)
    result = c.generate("extract", "system", "user", FactExtraction)
    assert result.facts[0].type == "weakness"
    url, payload = sent[0]
    assert url == "http://ollama:11434/api/chat"
    assert payload["options"]["num_ctx"] == 8192 and payload["stream"] is False
    assert payload["format"]["type"] == "object"                          # structured output schema sent
    assert len(sent) == 2 and "did not match the JSON schema" in sent[1][1]["messages"][-1]["content"]
    assert calls[0].attempts == 2 and calls[0].success


def test_gives_up_after_retries(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: FakeResponse("not json"))
    c = OllamaClient("http://x", "m", max_retries=1)
    with pytest.raises(LLMError):
        c.generate("extract", "s", "u", FactExtraction)


def test_context_too_long():
    c = OllamaClient("http://x", "m", num_ctx=4096)
    with pytest.raises(ContextTooLongError):
        c.generate("extract", "s", "u" * 20000, FactExtraction)


def test_missing_model(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: FakeResponse("", status=404))
    with pytest.raises(LLMError, match="ollama pull"):
        OllamaClient("http://x", "nomodel").generate("extract", "s", "u", FactExtraction)
