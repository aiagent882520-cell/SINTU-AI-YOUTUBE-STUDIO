import pytest
from fastapi import HTTPException
from app import pro_video_adapters as p
@pytest.mark.parametrize("provider",list(p.KEYS))
def test_guard(provider,monkeypatch):
    for k in p.KEYS[provider]: monkeypatch.delenv(k,raising=False)
    s={"allow_paid_upgrades":True,"global_locked":False,"zero_cost_mode":False}
    with pytest.raises(HTTPException): p.adapter_for(provider,s).submit("test")
    monkeypatch.setenv(p.KEYS[provider][0],"secret-test-key")
    with pytest.raises(HTTPException): p.adapter_for(provider,dict(s,allow_paid_upgrades=False)).submit("test")
def test_mock_job(monkeypatch):
    monkeypatch.setenv("VEO_API_KEY","secret-test-key")
    a=p.VeoAdapter({"allow_paid_upgrades":True,"global_locked":False,"zero_cost_mode":False})
    monkeypatch.setattr(a,"request",lambda *args,**kwargs:{"name":"models/test/operations/1"})
    result=a.submit("test")
    assert result=={"provider_id":"veo","status":"submitted","job_id":"models/test/operations/1"}
    assert "secret-test-key" not in str(result)
    with pytest.raises(HTTPException): a.result(None)
