import io
from html.parser import HTMLParser
from pathlib import Path
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image
from app import avatar_studio as a, main

def test_avatar_auth(monkeypatch):
    monkeypatch.setattr(main, "_auth_required", lambda: True)
    c=TestClient(main.app)
    assert c.get("/api/studio-flow/avatar/capabilities").status_code==401
    assert c.post("/api/studio-flow/avatar/jobs").status_code==401

def test_photo_validation():
    with pytest.raises(HTTPException) as exc: a.validate_photo(b"not an image","image/jpeg")
    assert exc.value.status_code==415
    b=io.BytesIO(); Image.new("RGB",(100,100)).save(b,format="PNG")
    a.validate_photo(b.getvalue(),"image/png")
    with pytest.raises(HTTPException): a.validate_photo(b.getvalue(),"text/plain")

def test_paid_lock(monkeypatch):
    monkeypatch.setenv("SINTU_ZERO_COST_MODE","true")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES","true")
    monkeypatch.setenv("SINTU_PAID_OWNER_APPROVED","true")
    with pytest.raises(HTTPException) as exc: a.engine_check("pro")
    assert exc.value.status_code==403

def test_phone_label():
    assert a.LABEL=="Voice-Visual Avatar (Not Lip-Sync)"
    assert a.capabilities()["phone"]==a.LABEL

def test_studio_html():
    class Audit(HTMLParser):
        def __init__(self): super().__init__(); self.ids=[]; self.tabs=[]
        def handle_starttag(self,tag,attrs):
            d=dict(attrs)
            if "id" in d: self.ids.append(d["id"])
            if "data-tab" in d: self.tabs.append(d["data-tab"])
    html=(Path(main.STATIC)/"studio_flow.html").read_text()
    audit=Audit(); audit.feed(html)
    assert len(audit.ids)==len(set(audit.ids))
    assert "videoPrompt" in audit.ids and "avatar" in audit.tabs
    assert "generateVideo" in audit.ids and "avatarGenerate" in audit.ids
