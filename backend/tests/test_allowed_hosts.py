"""Filtro de Host en producción: la revisión de salud de Railway llega con
Host healthcheck.railway.app y debe pasar SOLO a /health (si no, Railway
nunca pone en línea un despliegue nuevo de la web)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.main import AllowedHostsMiddleware


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "DEBUG", False)
    monkeypatch.setattr(settings, "ALLOWED_HOSTS", "iaradio.online,www.iaradio.online")
    app = FastAPI()
    app.add_middleware(AllowedHostsMiddleware)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/v1/x")
    def other():
        return {"ok": True}

    return TestClient(app)


def test_railway_healthcheck_reaches_health(client):
    assert client.get("/health", headers={"host": "healthcheck.railway.app"}).status_code == 200


def test_railway_healthcheck_host_cannot_reach_anything_else(client):
    assert client.get("/api/v1/x", headers={"host": "healthcheck.railway.app"}).status_code == 400


def test_unknown_host_still_blocked_and_own_domain_allowed(client):
    assert client.get("/health", headers={"host": "evil.example"}).status_code == 400
    assert client.get("/api/v1/x", headers={"host": "www.iaradio.online"}).status_code == 200
