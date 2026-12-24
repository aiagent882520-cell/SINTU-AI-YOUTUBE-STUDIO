from html.parser import HTMLParser
from fastapi.testclient import TestClient
from app import main

class Audit(HTMLParser):
    def __init__(self): super().__init__(); self.ids=[]; self.links=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if "id" in a:self.ids.append(a["id"])
        if tag=="a" and a.get("href") in {"/phase1","/studio-flow"}:self.links.append(a["href"])

def test_studio_flow_redirects_when_logged_out(monkeypatch):
    monkeypatch.setattr(main,"_auth_required",lambda:True)
    r=TestClient(main.app,follow_redirects=False).get("/studio-flow")
    assert r.status_code==303 and r.headers["location"]=="/login"

def test_studio_flow_page_and_dashboard_are_clean(monkeypatch):
    monkeypatch.setattr(main,"_auth_required",lambda:False)
    c=TestClient(main.app); r=c.get("/studio-flow"); assert r.status_code==200
    assert "SINTU AI Studio Flow" in r.text
    assert "googleflow" not in r.text.lower() and "google flow" not in r.text.lower()
    a=Audit();a.feed(r.text);assert len(a.ids)==len(set(a.ids))
    home=c.get("/");assert home.status_code==200
    assert 'href="/phase1"' in home.text and 'href="/studio-flow"' in home.text
    a=Audit();a.feed(home.text);assert len(a.ids)==len(set(a.ids))
