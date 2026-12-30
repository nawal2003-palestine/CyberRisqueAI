"""Small client for the CyberRisk AI backend API."""
import os

import httpx

BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
API_KEY = os.getenv("API_KEY", "change-me")
N8N_WEBHOOK_URL = os.getenv("N8N_WEBHOOK_URL", "http://127.0.0.1:5678/webhook/cyberrisk-assessment")


class APIError(Exception):
    pass


class Backend:
    def __init__(self, user: str = "analyst"):
        self.headers = {"X-API-Key": API_KEY, "X-User": user}

    def _call(self, method, path, timeout=60, **kw):
        try:
            r = httpx.request(method, f"{BACKEND_URL}{path}", headers=self.headers, timeout=timeout, **kw)
        except httpx.HTTPError as exc:
            raise APIError(f"Backend not reachable ({BACKEND_URL}): {exc}")
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except Exception:
                detail = r.text
            raise APIError(f"{r.status_code}: {detail}")
        return r

    def get(self, path, **kw):
        return self._call("GET", path, **kw).json()

    def post(self, path, **kw):
        return self._call("POST", path, **kw).json()

    def patch(self, path, json):
        return self._call("PATCH", path, json=json).json()

    def delete(self, path):
        return self._call("DELETE", path).json()

    def download(self, path) -> bytes:
        return self._call("GET", path, timeout=120).content

    def health(self) -> bool:
        try:
            return httpx.get(f"{BACKEND_URL}/health", timeout=5).status_code == 200
        except httpx.HTTPError:
            return False


def trigger_n8n(assessment_id: int) -> None:
    try:
        r = httpx.post(N8N_WEBHOOK_URL, json={"assessment_id": assessment_id}, timeout=20)
    except httpx.HTTPError as exc:
        raise APIError(f"n8n not reachable ({N8N_WEBHOOK_URL}): {exc}")
    if r.status_code >= 400:
        raise APIError(f"n8n answered {r.status_code}: {r.text[:300]}. Is the workflow imported and ACTIVE?")
