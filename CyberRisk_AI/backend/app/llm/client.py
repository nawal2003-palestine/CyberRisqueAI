"""Client for the local LLM runtime (Ollama).

Key protections:
- structured outputs: the JSON schema is sent in the "format" field, so Ollama
  constrains the answer to valid JSON;
- the context window (num_ctx) is set explicitly and the prompt size is checked
  BEFORE the call (Ollama silently truncates prompts that are too long);
- the answer is validated with Pydantic; on failure we retry and tell the model
  what was wrong.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Callable, Optional, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.ingestion.chunker import estimate_tokens
from app.schemas.llm_schemas import inline_schema

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

OUTPUT_TOKEN_RESERVE = 2500


class LLMError(RuntimeError):
    pass


class ContextTooLongError(LLMError):
    pass


class CallRecord(BaseModel):
    stage: str
    model: str
    prompt_chars: int
    response_chars: int = 0
    duration_s: float = 0
    attempts: int = 1
    success: bool = True
    error: str = ""


class OllamaClient:
    def __init__(self, base_url: str, model: str, num_ctx: int = 8192, timeout: float = 600,
                 temperature: float = 0.1, max_retries: int = 2,
                 on_call: Optional[Callable[[CallRecord], None]] = None, keep_alive: str = "30m",
                 num_predict: int = 2500):
        self.base_url = base_url.rstrip("/")
        self.num_predict = num_predict
        self.keep_alive = keep_alive
        self.model = model
        self.num_ctx = num_ctx
        self.timeout = timeout
        self.temperature = temperature
        self.max_retries = max_retries
        self.on_call = on_call

    # ---- health ----------------------------------------------------------
    def health(self) -> dict:
        try:
            r = httpx.get(f"{self.base_url}/api/tags", timeout=10)
            r.raise_for_status()
            models = [m["name"] for m in r.json().get("models", [])]
            return {"reachable": True, "models": models, "model_available": any(
                m == self.model or m.split(":")[0] == self.model for m in models)}
        except Exception as exc:
            return {"reachable": False, "error": str(exc), "models": [], "model_available": False}

    # ---- main call -------------------------------------------------------
    def generate(self, stage: str, system: str, user: str, schema: type[T]) -> T:
        prompt_tokens = estimate_tokens(system) + estimate_tokens(user)
        if prompt_tokens + OUTPUT_TOKEN_RESERVE > self.num_ctx:
            raise ContextTooLongError(
                f"Prompt (~{prompt_tokens} tokens) does not fit in num_ctx={self.num_ctx}. "
                "Increase OLLAMA_NUM_CTX in the .env file or reduce llm.sentences_per_call in the configuration.")

        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        record = CallRecord(stage=stage, model=self.model, prompt_chars=len(system) + len(user))
        start = time.time()
        last_error = ""
        for attempt in range(1, self.max_retries + 2):
            record.attempts = attempt
            content = ""
            try:
                content = self._chat(messages, inline_schema(schema))
                record.response_chars = len(content)
                result = schema.model_validate_json(content)
                record.duration_s = round(time.time() - start, 2)
                self._emit(record)
                return result
            except (ValidationError, json.JSONDecodeError) as exc:
                last_error = f"Invalid JSON structure: {str(exc)[:800]}"
                log.warning("[%s] attempt %d: %s", stage, attempt, last_error)
                messages = messages[:2] + [
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": "Your previous answer did not match the JSON schema. "
                                                f"Error: {last_error}. Answer again with valid JSON only."}]
            except httpx.HTTPError as exc:
                last_error = f"Ollama request failed: {exc}"
                log.warning("[%s] attempt %d: %s", stage, attempt, last_error)
                time.sleep(2 * attempt)

        record.success, record.error = False, last_error
        record.duration_s = round(time.time() - start, 2)
        self._emit(record)
        raise LLMError(f"[{stage}] failed after {record.attempts} attempts: {last_error}")

    def _chat(self, messages: list[dict], schema: dict) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "format": schema,
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {"temperature": self.temperature, "num_ctx": self.num_ctx, "repeat_penalty": 1.1,
                        "num_predict": self.num_predict},
        }
        r = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=self.timeout)
        if r.status_code == 404:
            raise LLMError(f"Model '{self.model}' not found in Ollama. Run: ollama pull {self.model}")
        r.raise_for_status()
        return r.json()["message"]["content"]

    def _emit(self, record: CallRecord):
        if self.on_call:
            try:
                self.on_call(record)
            except Exception:                       # logging must never break the pipeline
                log.exception("Could not record LLM call")
