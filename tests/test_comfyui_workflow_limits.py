"""Regression coverage for bounded owner-configured ComfyUI workflow files."""
import json

from app import comfyui_client


def _load(tmp_path, monkeypatch, payload):
    path = tmp_path / "workflow.json"
    path.write_bytes(payload if isinstance(payload, bytes) else payload.encode("utf-8"))
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(path))
    return comfyui_client._load_api_workflow("COMFYUI_IMAGE_WORKFLOW_PATH")


def test_invalid_utf8_workflow_fails_closed(tmp_path, monkeypatch):
    loaded, configured, reason = _load(tmp_path, monkeypatch, b'{"1":\xff}')
    assert loaded is None
    assert configured is False
    assert "could not be read" in reason


def test_workflow_rejects_node_id_longer_than_64_characters(tmp_path, monkeypatch):
    payload = json.dumps({
        "n" * 65: {"class_type": "NoOp", "inputs": {}}
    })
    loaded, configured, reason = _load(tmp_path, monkeypatch, payload)
    assert loaded is None
    assert configured is False
    assert "bounded class_type and inputs" in reason


def test_workflow_rejects_more_than_512_inputs_on_a_node(tmp_path, monkeypatch):
    payload = json.dumps({
        "1": {"class_type": "NoOp", "inputs": {
            "input_" + str(index): index for index in range(513)
        }}
    })
    loaded, configured, reason = _load(tmp_path, monkeypatch, payload)
    assert loaded is None
    assert configured is False
    assert "bounded class_type and inputs" in reason


def test_workflow_accepts_exact_node_and_input_limits(tmp_path, monkeypatch):
    inputs = {"input_" + str(index): index for index in range(512)}
    inputs["input_0"] = "__SINTU_PROMPT__"
    payload = json.dumps({
        "n" * 64: {"class_type": "C" * 128, "inputs": inputs}
    })
    loaded, configured, reason = _load(tmp_path, monkeypatch, payload)
    assert configured is True
    assert reason is None
    assert len(loaded) == 1

def test_deeply_nested_workflow_json_fails_closed(tmp_path, monkeypatch):
    nested = "[" * 2000 + "0" + "]" * 2000
    payload = (
        '{"1":{"class_type":"NoOp","inputs":{"__SINTU_PROMPT__":'
        + nested
        + '}}}'
    )
    loaded, configured, reason = _load(tmp_path, monkeypatch, payload)
    assert loaded is None
    assert configured is False
    assert "64-level" in reason

def test_workflow_nesting_scanner_ignores_brackets_inside_strings():
    assert comfyui_client._has_excessive_json_nesting('{"prompt":"[[[[{{{{"}') is False


def test_workflow_nesting_scanner_accepts_exact_depth_limit():
    payload = "[" * 64 + "0" + "]" * 64
    assert comfyui_client._has_excessive_json_nesting(payload) is False
    assert comfyui_client._has_excessive_json_nesting("[" * 65 + "0" + "]" * 65) is True
