"""End-to-end authentication navigation smoke tests for the browser and API boundary."""
from fastapi.testclient import TestClient

from app import main


def test_logged_out_html_pages_redirect_to_login(monkeypatch):
    monkeypatch.setattr(main, "_auth_required", lambda: True)
    client = TestClient(main.app, follow_redirects=False)
    for path in ("/", "/phase1", "/phase2", "/panels"):
        response = client.get(path, headers={"accept": "text/html"})
        assert response.status_code == 303, (path, response.status_code, response.text)
        assert response.headers["location"] == "/login"


def test_logged_out_api_requests_keep_json_401(monkeypatch):
    monkeypatch.setattr(main, "_auth_required", lambda: True)
    client = TestClient(main.app, follow_redirects=False)
    response = client.get("/api/automation/engines", headers={"accept": "application/json"})
    assert response.status_code == 401
    assert response.json() == {"detail": "Admin login required."}


def test_auth_session_endpoint_is_public_but_reports_logged_out(monkeypatch):
    monkeypatch.setattr(main, "_auth_required", lambda: True)
    response = TestClient(main.app).get("/api/auth/session")
    assert response.status_code == 200
    assert response.json()["authenticated"] is False
