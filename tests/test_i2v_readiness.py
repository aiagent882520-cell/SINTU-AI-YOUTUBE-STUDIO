import json
from app import i2v_studio
from app import comfyui_client


def test_readiness_missing_workflow_still_checks_server(monkeypatch):
    monkeypatch.delenv("SINTU_I2V_WORKFLOW", raising=False)
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    calls = []

    def request(url, timeout):
        calls.append(url)
        return b"{}"

    monkeypatch.setattr(comfyui_client, "_request", request)
    result = i2v_studio.i2v_readiness()
    assert not result["ready"]
    assert not result["workflow_configured"]
    assert not result["workflow_valid"]
    assert result["server_reachable"]
    assert not result["paid_api_used"]
    assert "API workflow file path is not configured" in result["reason"]
    assert calls == ["http://127.0.0.1:8188/system_stats"]


def test_readiness_missing_workflow_and_unreachable_server(monkeypatch):
    monkeypatch.delenv("SINTU_I2V_WORKFLOW", raising=False)
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")

    def request(url, timeout):
        raise OSError("connection refused")

    monkeypatch.setattr(comfyui_client, "_request", request)
    result = i2v_studio.i2v_readiness()
    assert not result["ready"]
    assert not result["server_reachable"]
    assert "API workflow file path is not configured" in result["reason"]
    assert "ComfyUI server did not respond" in result["reason"]
    assert not result["paid_api_used"]


def test_readiness_checks_nodes_without_generation(monkeypatch, tmp_path):
    path = tmp_path / "workflow.json"
    path.write_text(json.dumps({"1": {"class_type": "Example", "inputs": {"image": "{{IMAGE}}", "text": "{{PROMPT}}"}}}))
    monkeypatch.setenv("SINTU_I2V_WORKFLOW", str(path))
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    calls = []

    def request(url, timeout):
        calls.append(url)
        return b"{}"

    monkeypatch.setattr(comfyui_client, "_request", request)
    result = i2v_studio.i2v_readiness()
    assert result["server_reachable"]
    assert result["missing_nodes"] == ["Example"]
    assert not result["ready"]
    assert all(url.endswith(("/system_stats", "/object_info")) for url in calls)

    monkeypatch.setattr(comfyui_client, "_request", lambda url, timeout: b'{"Example": {}}')
    assert i2v_studio.i2v_readiness()["ready"]
