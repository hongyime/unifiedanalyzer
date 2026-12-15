"""T01: OptionalTokenMiddleware — enforced only when API_TOKEN is set."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.app import OptionalTokenMiddleware


def _client(monkeypatch, token):
    if token is None:
        monkeypatch.delenv("API_TOKEN", raising=False)
    else:
        monkeypatch.setenv("API_TOKEN", token)
    app = FastAPI()
    app.add_middleware(OptionalTokenMiddleware)

    @app.get("/api/entities")
    async def entities():
        return {"ok": True}

    @app.get("/api/health")
    async def health():
        return {"ok": True}

    @app.get("/other")
    async def other():
        return {"ok": True}

    return TestClient(app, raise_server_exceptions=False)


def test_unset_token_is_open_local_mode(monkeypatch):
    client = _client(monkeypatch, None)
    assert client.get("/api/entities").status_code == 200


def test_set_token_requires_bearer(monkeypatch):
    client = _client(monkeypatch, "s3cret")
    assert client.get("/api/entities").status_code == 401
    assert client.get("/api/entities", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/entities", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_health_exempt_and_non_api_open_when_token_set(monkeypatch):
    client = _client(monkeypatch, "s3cret")
    assert client.get("/api/health").status_code == 200
    assert client.get("/other").status_code == 200
