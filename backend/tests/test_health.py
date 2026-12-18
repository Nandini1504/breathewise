from fastapi.testclient import TestClient

from app.config import Settings
from app.dependencies import get_settings
from app.main import create_app

from .helpers import SENTINEL_KEY


def _health(settings: Settings):
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as client:
        return client.get("/health")


def test_health_ok_without_key():
    response = _health(Settings(api_key=None))
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "breathewise-backend"
    assert body["cpcb_api_key_configured"] is False


def test_health_reports_key_presence_but_never_the_key():
    response = _health(Settings(api_key=SENTINEL_KEY))
    assert response.json()["cpcb_api_key_configured"] is True
    assert SENTINEL_KEY not in response.text


def test_settings_repr_hides_the_key():
    assert SENTINEL_KEY not in repr(Settings(api_key=SENTINEL_KEY))
