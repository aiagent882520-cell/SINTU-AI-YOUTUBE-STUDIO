"""End-to-end authentication navigation smoke tests for the browser and API boundary."""
from fastapi.testclient import TestClient

from app import main


def test_logged_out_html_pages_redirect_to_login(monkeypatch):
    monkeypatch.setattr(main, "_auth_required", lambda: True)
    client = TestClient(main.app, follow_redirects=False)
    for path in ("/", "/index.html", "/dashboard", "/phase1", "/phase2", "/panels"):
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


class _DashboardHTMLAudit:
    def __init__(self):
        from html.parser import HTMLParser

        class Parser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.ids = []
                self.links = []

            def handle_starttag(self, tag, attrs):
                values = dict(attrs)
                if "id" in values:
                    self.ids.append(values["id"])
                if tag == "a" and values.get("href") in {"/phase1", "/phase2"}:
                    self.links.append((values["href"], "".join(values.get("aria-label", ""))))

        self.parser = Parser()

    def parse(self, html):
        self.parser.feed(html)
        return self.parser.ids, self.parser.links


def test_dashboard_has_separate_phase1_and_studio_flow_cards_without_duplicate_ids(monkeypatch):
    monkeypatch.setattr(main, "_auth_required", lambda: False)
    response = TestClient(main.app).get("/dashboard")
    assert response.status_code == 200
    html = response.text
    assert 'href="/phase1"' in html and "Phase 1 · Script &amp; Story Studio" in html
    assert 'href="/phase2"' in html and "SINTU AI Studio Flow" in html
    audit = _DashboardHTMLAudit()
    ids, _links = audit.parse(html)
    assert len(ids) == len(set(ids)), "Dashboard HTML contains duplicate DOM ids"
