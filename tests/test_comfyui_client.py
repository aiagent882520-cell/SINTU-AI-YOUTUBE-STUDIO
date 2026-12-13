import json

from app import comfyui_client


def api_workflow():
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "model.safetensors"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {
            "text": "__SINTU_PROMPT__", "clip": ["1", 1],
            "width": "__SINTU_WIDTH__", "height": "__SINTU_HEIGHT__",
            "frames": "__SINTU_FRAMES__", "fps": "__SINTU_FPS__",
        }},
        "3": {"class_type": "SaveImage", "inputs": {"images": ["2", 0]}},
    }


def mock_comfy_request(url, data=None, timeout=30):
    if url.endswith("/system_stats"):
        return b'{"system":{}}'
    return b'{"CheckpointLoaderSimple": {}, "CLIPTextEncode": {}, "SaveImage": {}}'


def test_comfyui_placeholder_replacement_supports_nested_workflows():
    workflow = {"6": {"inputs": {"text": "__SINTU_PROMPT__", "negative": "__SINTU_NEGATIVE__",
                                 "width": "__SINTU_WIDTH__", "height": "__SINTU_HEIGHT__",
                                 "seed": "__SINTU_SEED__"}}}
    result = comfyui_client._replace_placeholders(workflow, "A cinematic scene", "watermark", 720, 1280, 12345)
    assert result["6"]["inputs"] == {"text": "A cinematic scene", "negative": "watermark",
                                     "width": 720, "height": 1280, "seed": 12345}


def test_comfyui_workflow_status_checks_live_server_and_installed_nodes(tmp_path, monkeypatch):
    image_workflow = tmp_path / "image.json"
    video_workflow = tmp_path / "video.json"
    image_workflow.write_text(json.dumps(api_workflow()), encoding="utf-8")
    video_workflow.write_text(json.dumps(api_workflow()), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(image_workflow))
    monkeypatch.setenv("COMFYUI_VIDEO_WORKFLOW_PATH", str(video_workflow))
    monkeypatch.setattr(comfyui_client, "_request", mock_comfy_request)
    image_status = comfyui_client.image_workflow_status()
    video_status = comfyui_client.video_workflow_status()
    assert image_status["available"] is True
    assert image_status["server_reachable"] is True
    assert image_status["workflow_valid"] is True
    assert video_status["available"] is True
    assert video_status["nodes_verified"] is True
    assert video_status["missing_nodes"] == []


def test_comfyui_reports_missing_custom_nodes(tmp_path, monkeypatch):
    workflow = tmp_path / "video.json"
    data = api_workflow()
    data["4"] = {"class_type": "VHS_VideoCombine", "inputs": {"images": ["3", 0]}}
    workflow.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setenv("COMFYUI_VIDEO_WORKFLOW_PATH", str(workflow))
    monkeypatch.setattr(comfyui_client, "_request", mock_comfy_request)
    status = comfyui_client.video_workflow_status()
    assert status["server_reachable"] is True
    assert status["nodes_verified"] is True
    assert status["missing_nodes"] == ["VHS_VideoCombine"]
    assert status["available"] is False
    assert "VHS_VideoCombine" in status["reason"]


def test_comfyui_reports_server_unavailable_even_when_workflow_is_valid(tmp_path, monkeypatch):
    workflow = tmp_path / "image.json"
    workflow.write_text(json.dumps(api_workflow()), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(workflow))
    def unavailable(*args, **kwargs):
        raise TimeoutError("offline")
    monkeypatch.setattr(comfyui_client, "_request", unavailable)
    status = comfyui_client.image_workflow_status()
    assert status["workflow_configured"] is True
    assert status["workflow_valid"] is True
    assert status["server_reachable"] is False
    assert status["available"] is False
    assert "did not respond" in status["reason"]


def test_comfyui_rejects_invalid_workflow_nodes(tmp_path, monkeypatch):
    workflow = tmp_path / "image.json"
    workflow.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(workflow))
    status = comfyui_client.image_workflow_status()
    assert status["available"] is False
    assert status["workflow_valid"] is False
    assert "non-empty" in status["reason"]


def test_comfyui_rejects_non_loopback_server(tmp_path, monkeypatch):
    workflow = tmp_path / "image.json"
    workflow.write_text(json.dumps(api_workflow()), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_BASE_URL", "https://example.com")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(workflow))
    status = comfyui_client.image_workflow_status()
    assert status["available"] is False
    assert "localhost" in status["reason"]


def test_comfyui_allows_docker_host_bridge_for_local_service(tmp_path, monkeypatch):
    workflow = tmp_path / "image.json"
    workflow.write_text(json.dumps(api_workflow()), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://host.docker.internal:8188")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(workflow))
    monkeypatch.setattr(comfyui_client, "_request", mock_comfy_request)
    assert comfyui_client.image_workflow_status()["available"] is True


def test_comfyui_video_workflow_requires_frame_and_fps_placeholders(tmp_path, monkeypatch):
    workflow = tmp_path / "video.json"
    data = api_workflow()
    del data["2"]["inputs"]["frames"]
    del data["2"]["inputs"]["fps"]
    workflow.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setenv("COMFYUI_VIDEO_WORKFLOW_PATH", str(workflow))
    status = comfyui_client.video_workflow_status()
    assert status["available"] is False
    assert "__SINTU_FRAMES__" in status["reason"]
    assert "__SINTU_FPS__" in status["reason"]


def test_comfyui_video_output_finds_mp4_and_webm_metadata():
    entry = {"outputs": {
        "12": {"gifs": [
            {"filename": "preview.gif", "subfolder": "clips", "type": "output"},
            {"filename": "final.mp4", "subfolder": "clips", "type": "output"},
        ]},
        "13": {"videos": [{"filename": "alternate.webm", "type": "output"}]},
    }}
    items = comfyui_client._video_output_items(entry)
    assert [item["filename"] for item in items] == ["preview.gif", "final.mp4", "alternate.webm"]
    assert next(item for item in items if item["filename"] == "final.mp4")["subfolder"] == "clips"


def test_comfyui_video_output_ignores_malformed_nodes_and_entries():
    entry = {"outputs": {
        "1": None,
        "2": {"gifs": "not-a-list", "videos": [None, "clip.mp4", {"filename": 42}]},
    }}
    assert comfyui_client._video_output_items(entry) == []


def test_comfyui_video_history_error_extracts_execution_failure():
    entry = {"status": {"messages": [
        ["execution_start", {}],
        ["execution_error", {"exception_message": "Missing model weights"}],
    ]}}
    assert comfyui_client._video_history_error(entry) == "Missing model weights"


def test_comfyui_video_history_without_failure_returns_none():
    assert comfyui_client._video_history_error({"status": {"messages": [["execution_success", {}]]}}) is None


def test_comfyui_video_generation_polls_history_and_downloads_mp4(tmp_path, monkeypatch):
    workflow = tmp_path / "video.json"
    workflow.write_text(json.dumps({
        "1": {"class_type": "TextEncode", "inputs": {"text": "__SINTU_PROMPT__"}},
        "2": {"class_type": "VideoSampler", "inputs": {
            "width": "__SINTU_WIDTH__", "height": "__SINTU_HEIGHT__",
            "length": "__SINTU_FRAMES__", "fps": "__SINTU_FPS__",
        }},
    }), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_VIDEO_WORKFLOW_PATH", str(workflow))
    monkeypatch.setattr(comfyui_client, "video_workflow_status", lambda: {
        "available": True, "base_url": "http://127.0.0.1:8188"
    })
    monkeypatch.setattr(comfyui_client.time, "sleep", lambda *_: None)
    calls = []
    def fake_request(url, data=None, timeout=30):
        calls.append(url)
        if url.endswith("/prompt"):
            return b'{"prompt_id":"job-123"}'
        if "/history/" in url:
            return json.dumps({"job-123": {"outputs": {
                "9": {"gifs": [{"filename": "final.mp4", "subfolder": "sintu", "type": "output"}]}
            }}}).encode()
        if "/view?" in url:
            return b"fake-mp4-bytes"
        raise AssertionError("Unexpected ComfyUI URL: " + url)
    monkeypatch.setattr(comfyui_client, "_request", fake_request)
    media_calls = []
    def fake_media(url, timeout, max_bytes, media_kind):
        media_calls.append(url)
        assert "/view?" in url and "final.mp4" in url
        assert media_kind == "video"
        return b"fake-mp4-bytes"
    monkeypatch.setattr(comfyui_client, "_request_media", fake_media)
    result = comfyui_client.generate_video_bytes("A moving scene", 720, 1280, 96, 24, timeout_seconds=5)
    assert result == b"fake-mp4-bytes"
    assert any("/history/job-123" in url for url in calls)
    assert any("/view?" in url and "final.mp4" in url for url in media_calls)


def test_comfyui_video_generation_stops_on_history_execution_error(tmp_path, monkeypatch):
    workflow = tmp_path / "video.json"
    workflow.write_text(json.dumps({
        "1": {"class_type": "TextEncode", "inputs": {"text": "__SINTU_PROMPT__"}},
        "2": {"class_type": "VideoSampler", "inputs": {
            "width": "__SINTU_WIDTH__", "height": "__SINTU_HEIGHT__",
            "length": "__SINTU_FRAMES__", "fps": "__SINTU_FPS__",
        }},
    }), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_VIDEO_WORKFLOW_PATH", str(workflow))
    monkeypatch.setattr(comfyui_client, "video_workflow_status", lambda: {
        "available": True, "base_url": "http://127.0.0.1:8188"
    })
    monkeypatch.setattr(comfyui_client.time, "sleep", lambda *_: None)
    def fake_request(url, data=None, timeout=30):
        if url.endswith("/prompt"):
            return b'{"prompt_id":"job-err"}'
        if "/history/" in url:
            return json.dumps({"job-err": {"status": {"messages": [
                ["execution_error", {"exception_message": "Missing video model"}]
            ]}, "outputs": {}}}).encode()
        raise AssertionError("Failed execution must not request an output file")
    monkeypatch.setattr(comfyui_client, "_request", fake_request)
    try:
        comfyui_client.generate_video_bytes("A moving scene", 720, 1280, 96, 24, timeout_seconds=5)
        assert False, "Expected workflow execution failure"
    except comfyui_client.ComfyUIUnavailable as exc:
        assert "Missing video model" in str(exc)


def test_comfyui_detects_missing_checkpoint_from_object_info():
    workflow = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "missing-model.safetensors"}}
    }
    object_info = {
        "CheckpointLoaderSimple": {
            "input": {"required": {"ckpt_name": ["COMBO", {"options": ["available-model.safetensors"]}]}}
        }
    }
    missing = comfyui_client._missing_model_files(workflow, object_info)
    assert missing == [{
        "node_id": "1", "node_type": "CheckpointLoaderSimple",
        "input": "ckpt_name", "configured": "missing-model.safetensors"
    }]


def test_comfyui_accepts_installed_checkpoint_from_object_info():
    workflow = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "available-model.safetensors"}}
    }
    object_info = {
        "CheckpointLoaderSimple": {
            "input": {"required": {"ckpt_name": ["COMBO", {"options": ["available-model.safetensors"]}]}}
        }
    }
    assert comfyui_client._missing_model_files(workflow, object_info) == []


def test_comfyui_reports_missing_nodes_and_model_files_together(tmp_path, monkeypatch):
    workflow = tmp_path / "video.json"
    data = api_workflow()
    data["1"]["inputs"]["ckpt_name"] = "missing-model.safetensors"
    data["4"] = {"class_type": "VHS_VideoCombine", "inputs": {"images": ["3", 0]}}
    workflow.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setenv("COMFYUI_VIDEO_WORKFLOW_PATH", str(workflow))

    def request_with_partial_node_info(url, data=None, timeout=30):
        if url.endswith("/system_stats"):
            return b'{"system":{}}'
        return json.dumps({
            "CheckpointLoaderSimple": {
                "input": {"required": {"ckpt_name": ["COMBO", {"options": ["installed.safetensors"]}]}}
            },
            "CLIPTextEncode": {}, "SaveImage": {},
        }).encode()

    monkeypatch.setattr(comfyui_client, "_request", request_with_partial_node_info)
    status = comfyui_client.video_workflow_status()
    assert status["missing_nodes"] == ["VHS_VideoCombine"]
    assert status["missing_models"] == [{
        "node_id": "1", "node_type": "CheckpointLoaderSimple",
        "input": "ckpt_name", "configured": "missing-model.safetensors"
    }]
    assert status["available"] is False


def test_comfyui_image_generation_submits_replaced_workflow_and_downloads_output(tmp_path, monkeypatch):
    workflow = tmp_path / "image.json"
    image_data = api_workflow()
    image_data["2"]["inputs"].pop("frames")
    image_data["2"]["inputs"].pop("fps")
    image_data["2"]["inputs"]["negative"] = "__SINTU_NEGATIVE__"
    workflow.write_text(json.dumps(image_data), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(workflow))
    monkeypatch.setattr(comfyui_client, "image_workflow_status", lambda: {
        "available": True, "base_url": "http://127.0.0.1:8188"
    })
    monkeypatch.setattr(comfyui_client.time, "sleep", lambda *_: None)
    calls = []
    submitted_workflows = []

    def fake_request(url, data=None, timeout=30):
        calls.append(url)
        if url.endswith("/prompt"):
            payload = json.loads(data.decode("utf-8"))
            submitted_workflows.append(payload["prompt"])
            return b'{"prompt_id":"image-job-1"}'
        if "/history/" in url:
            return json.dumps({"image-job-1": {"outputs": {
                "7": {"images": [{
                    "filename": "scene.png", "subfolder": "sintu", "type": "output"
                }]}
            }}}).encode()
        if "/view?" in url:
            assert "scene.png" in url
            return b"realistic-png-test-bytes"
        raise AssertionError("Unexpected ComfyUI URL: " + url)

    monkeypatch.setattr(comfyui_client, "_request", fake_request)
    from io import BytesIO
    from PIL import Image
    image_buffer = BytesIO()
    Image.new("RGB", (768, 1360), (30, 60, 90)).save(image_buffer, format="PNG")
    valid_png = image_buffer.getvalue()
    def fake_media(url, timeout, max_bytes, media_kind):
        assert "/view?" in url and "scene.png" in url
        assert media_kind == "image"
        return valid_png
    monkeypatch.setattr(comfyui_client, "_request_media", fake_media)
    result = comfyui_client.generate_image_bytes("A cinematic forest", 768, 1360, timeout_seconds=5)
    assert result == valid_png
    inputs = submitted_workflows[0]["2"]["inputs"]
    assert inputs["text"] == "A cinematic forest"
    assert inputs["width"] == 768
    assert inputs["height"] == 1360
    assert inputs["negative"] == "text, watermark, low quality, distorted, malformed, extra limbs"
    assert any("/history/image-job-1" in url for url in calls)



def test_comfyui_image_generation_stops_on_history_execution_error(tmp_path, monkeypatch):
    workflow = tmp_path / "image.json"
    data = api_workflow()
    data["2"]["inputs"].pop("frames")
    data["2"]["inputs"].pop("fps")
    workflow.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(workflow))
    monkeypatch.setattr(comfyui_client, "image_workflow_status", lambda: {
        "available": True, "base_url": "http://127.0.0.1:8188"
    })
    monkeypatch.setattr(comfyui_client.time, "sleep", lambda *_: None)

    def fake_request(url, data=None, timeout=30):
        if url.endswith("/prompt"):
            return b'{"prompt_id":"image-job-error"}'
        if "/history/" in url:
            return json.dumps({"image-job-error": {"status": {"messages": [
                ["execution_error", {"exception_message": "Missing image checkpoint"}]
            ]}, "outputs": {}}}).encode()
        raise AssertionError("Failed execution must not request an output file")

    monkeypatch.setattr(comfyui_client, "_request", fake_request)
    try:
        comfyui_client.generate_image_bytes("A cinematic forest", 768, 1360, timeout_seconds=5)
        assert False, "Expected workflow execution failure"
    except comfyui_client.ComfyUIUnavailable as exc:
        assert "Missing image checkpoint" in str(exc)



def test_comfyui_image_workflow_replaces_dimension_and_seed_placeholders_as_integers():
    workflow = {
        "1": {"class_type": "EmptyLatentImage", "inputs": {
            "width": "__SINTU_WIDTH__", "height": "__SINTU_HEIGHT__", "batch_size": 1,
        }},
        "2": {"class_type": "KSampler", "inputs": {"seed": "__SINTU_SEED__"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "__SINTU_PROMPT__"}},
    }
    replaced = comfyui_client._replace_placeholders(
        workflow, "A documentary scene", "bad anatomy", 768, 1360, 123456
    )
    assert replaced["1"]["inputs"]["width"] == 768
    assert isinstance(replaced["1"]["inputs"]["width"], int)
    assert replaced["1"]["inputs"]["height"] == 1360
    assert isinstance(replaced["1"]["inputs"]["height"], int)
    assert replaced["2"]["inputs"]["seed"] == 123456
    assert isinstance(replaced["2"]["inputs"]["seed"], int)
    assert replaced["3"]["inputs"]["text"] == "A documentary scene"


def test_comfyui_image_workflow_requires_prompt_and_dimensions(tmp_path, monkeypatch):
    workflow = tmp_path / "image.json"
    workflow.write_text(json.dumps({
        "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "__SINTU_PROMPT__"}}
    }), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(workflow))
    loaded, valid, reason = comfyui_client._load_api_workflow(
        "COMFYUI_IMAGE_WORKFLOW_PATH",
        ("__SINTU_PROMPT__", "__SINTU_WIDTH__", "__SINTU_HEIGHT__"),
    )
    assert loaded is None
    assert valid is False
    assert "WIDTH" in reason and "HEIGHT" in reason


def test_comfyui_checks_each_model_input_across_all_workflow_nodes():
    workflow = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {
            "ckpt_name": "missing-checkpoint.safetensors"
        }},
        "2": {"class_type": "LoraLoader", "inputs": {
            "model": ["1", 0], "clip": ["1", 1],
            "lora_name": "missing-style.safetensors"
        }},
        "3": {"class_type": "VAELoader", "inputs": {
            "vae_name": "available-vae.safetensors"
        }},
    }
    object_info = {
        "CheckpointLoaderSimple": {"input": {"required": {
            "ckpt_name": ["COMBO", {"options": ["base.safetensors"]}]
        }}},
        "LoraLoader": {"input": {"required": {
            "model": ["MODEL", {}], "clip": ["CLIP", {}],
            "lora_name": ["COMBO", {"options": ["style.safetensors"]}]
        }}},
        "VAELoader": {"input": {"required": {
            "vae_name": ["COMBO", {"options": ["available-vae.safetensors"]}]
        }}},
    }

    missing = comfyui_client._missing_model_files(workflow, object_info)

    assert [(item["node_id"], item["input"], item["configured"]) for item in missing] == [
        ("1", "ckpt_name", "missing-checkpoint.safetensors"),
        ("2", "lora_name", "missing-style.safetensors"),
    ]


def test_bundled_sd15_image_workflow_loads_without_manual_path(monkeypatch):
    monkeypatch.delenv("COMFYUI_IMAGE_WORKFLOW_PATH", raising=False)
    workflow, configured, reason = comfyui_client._load_api_workflow(
        "COMFYUI_IMAGE_WORKFLOW_PATH",
        ("__SINTU_PROMPT__", "__SINTU_WIDTH__", "__SINTU_HEIGHT__",
         "__SINTU_NEGATIVE__", "__SINTU_SEED__", "__SINTU_CHECKPOINT__"),
    )
    assert configured is True
    assert reason is None
    assert workflow["1"]["class_type"] == "CheckpointLoaderSimple"
    assert workflow["5"]["class_type"] == "KSampler"
    assert workflow["7"]["class_type"] == "SaveImage"


def test_bundled_workflow_auto_selects_first_installed_checkpoint(monkeypatch):
    monkeypatch.delenv("COMFYUI_IMAGE_WORKFLOW_PATH", raising=False)
    monkeypatch.delenv("COMFYUI_IMAGE_CHECKPOINT", raising=False)
    def request(url, data=None, timeout=30):
        if url.endswith("/system_stats"):
            return b'{"system":{}}'
        return json.dumps({
            "CheckpointLoaderSimple": {"input": {"required": {
                "ckpt_name": ["COMBO", {"options": ["first.safetensors", "second.safetensors"]}]
            }}},
            "CLIPTextEncode": {}, "EmptyLatentImage": {}, "KSampler": {},
            "VAEDecode": {}, "SaveImage": {},
        }).encode()
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setattr(comfyui_client, "_request", request)
    status = comfyui_client.image_workflow_status()
    assert status["available"] is True
    assert status["selected_checkpoint"] == "first.safetensors"


def test_bundled_workflow_reports_missing_checkpoint(monkeypatch):
    monkeypatch.delenv("COMFYUI_IMAGE_WORKFLOW_PATH", raising=False)
    monkeypatch.delenv("COMFYUI_IMAGE_CHECKPOINT", raising=False)
    def request(url, data=None, timeout=30):
        if url.endswith("/system_stats"):
            return b'{"system":{}}'
        return json.dumps({
            "CheckpointLoaderSimple": {"input": {"required": {
                "ckpt_name": ["COMBO", {"options": []}]
            }}},
            "CLIPTextEncode": {}, "EmptyLatentImage": {}, "KSampler": {},
            "VAEDecode": {}, "SaveImage": {},
        }).encode()
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setattr(comfyui_client, "_request", request)
    status = comfyui_client.image_workflow_status()
    assert status["available"] is False
    assert status["missing_models"][0]["configured"] == "No installed checkpoint found"


def test_bundled_workflow_injects_selected_checkpoint_into_generation(monkeypatch):
    monkeypatch.delenv("COMFYUI_IMAGE_WORKFLOW_PATH", raising=False)
    monkeypatch.setattr(comfyui_client, "image_workflow_status", lambda: {
        "available": True, "base_url": "http://127.0.0.1:8188",
        "selected_checkpoint": "verified.safetensors",
    })
    monkeypatch.setattr(comfyui_client.time, "sleep", lambda *_: None)
    submitted = []
    def request(url, data=None, timeout=30):
        if url.endswith("/prompt"):
            submitted.append(json.loads(data.decode())["prompt"])
            return b'{"prompt_id":"bundled-job"}'
        if "/history/" in url:
            return json.dumps({"bundled-job": {"outputs": {
                "7": {"images": [{"filename": "result.png", "type": "output"}]}
            }}}).encode()
        if "/view?" in url:
            return b"png-bytes"
        raise AssertionError(url)
    monkeypatch.setattr(comfyui_client, "_request", request)
    from io import BytesIO
    from PIL import Image
    image_buffer = BytesIO()
    Image.new("RGB", (768, 1360), (90, 70, 40)).save(image_buffer, format="PNG")
    valid_png = image_buffer.getvalue()
    def fake_media(url, timeout, max_bytes, media_kind):
        assert "/view?" in url and "result.png" in url
        assert media_kind == "image"
        return valid_png
    monkeypatch.setattr(comfyui_client, "_request_media", fake_media)
    assert comfyui_client.generate_image_bytes("A fort at sunrise", 768, 1360, timeout_seconds=5) == valid_png
    assert submitted[0]["1"]["inputs"]["ckpt_name"] == "verified.safetensors"
    assert submitted[0]["4"]["inputs"]["width"] == 768
    assert submitted[0]["4"]["inputs"]["height"] == 1360
    assert submitted[0]["2"]["inputs"]["text"] == "A fort at sunrise"

    
def test_bundled_workflow_rejects_configured_checkpoint_not_installed(monkeypatch):
    monkeypatch.delenv("COMFYUI_IMAGE_WORKFLOW_PATH", raising=False)
    monkeypatch.setenv("COMFYUI_IMAGE_CHECKPOINT", "missing.safetensors")
    def request(url, data=None, timeout=30):
        if url.endswith("/system_stats"):
            return b'{"system":{}}'
        return json.dumps({
            "CheckpointLoaderSimple": {"input": {"required": {
                "ckpt_name": ["COMBO", {"options": []}]
            }}},
            "CLIPTextEncode": {}, "EmptyLatentImage": {}, "KSampler": {},
            "VAEDecode": {}, "SaveImage": {},
        }).encode()
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setattr(comfyui_client, "_request", request)
    status = comfyui_client.image_workflow_status()
    assert status["available"] is False
    assert status["missing_models"][0]["configured"] == "missing.safetensors"

def test_comfyui_generation_request_rejects_invalid_prompts_and_dimensions():
    import pytest

    invalid = [
        ("", 768, 1360),
        ("x" * 4001, 768, 1360),
        ("valid prompt", 63, 1360),
        ("valid prompt", 2056, 1360),
        ("valid prompt", 768, 1361),
        ("valid prompt", 2048, 2048),
    ]
    for prompt, width, height in invalid:
        with pytest.raises(comfyui_client.ComfyUIUnavailable):
            comfyui_client._validate_generation_request(prompt, width, height, 240)


def test_comfyui_generation_request_rejects_boolean_and_invalid_timeout():
    import pytest

    for width, timeout in ((True, 240), (768, 0), (768, 901)):
        with pytest.raises(comfyui_client.ComfyUIUnavailable):
            comfyui_client._validate_generation_request("valid prompt", width, 1360, timeout)


def test_comfyui_video_request_rejects_excessive_frames_and_fps():
    import pytest

    for frames, fps in ((0, 24), (1201, 24), (96, 0), (96, 61), (True, 24)):
        with pytest.raises(comfyui_client.ComfyUIUnavailable):
            comfyui_client._validate_generation_request(
                "valid prompt", 720, 1280, 600, frames=frames, fps=fps
            )


def test_comfyui_generation_rejects_unsafe_dimensions_before_server_probe(monkeypatch):
    import pytest

    def unexpected_probe():
        raise AssertionError("invalid requests must be rejected before contacting ComfyUI")

    monkeypatch.setattr(comfyui_client, "image_workflow_status", unexpected_probe)
    with pytest.raises(comfyui_client.ComfyUIUnavailable):
        comfyui_client.generate_image_bytes("valid prompt", 8192, 8192)

def test_comfyui_generation_request_accepts_supported_portrait_boundary():
    comfyui_client._validate_generation_request("A documentary scene", 1536, 2048, 900)


def test_comfyui_video_generation_rejects_invalid_request_before_server_probe(monkeypatch):
    import pytest

    def unexpected_probe():
        raise AssertionError("invalid video requests must be rejected before contacting ComfyUI")

    monkeypatch.setattr(comfyui_client, "video_workflow_status", unexpected_probe)
    with pytest.raises(comfyui_client.ComfyUIUnavailable):
        comfyui_client.generate_video_bytes("valid prompt", 720, 1280, 1201, 24)



def test_comfyui_rejects_workflow_larger_than_two_mib(tmp_path, monkeypatch):
    workflow = tmp_path / "oversized.json"
    workflow.write_text(' ' * (2 * 1024 * 1024 + 1), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(workflow))
    loaded, configured, reason = comfyui_client._load_api_workflow("COMFYUI_IMAGE_WORKFLOW_PATH")
    assert loaded is None
    assert configured is False
    assert "2 MiB" in reason


def test_comfyui_rejects_workflow_with_more_than_500_nodes(tmp_path, monkeypatch):
    workflow = tmp_path / "too-many-nodes.json"
    data = {
        str(index): {"class_type": "NoOp", "inputs": {}}
        for index in range(501)
    }
    workflow.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(workflow))
    loaded, configured, reason = comfyui_client._load_api_workflow("COMFYUI_IMAGE_WORKFLOW_PATH")
    assert loaded is None
    assert configured is False
    assert "500-node" in reason


def test_comfyui_rejects_workflow_node_with_oversized_class_type_or_inputs(tmp_path, monkeypatch):
    workflow = tmp_path / "oversized-node.json"
    data = {"1": {"class_type": "N" * 129, "inputs": {}}}
    workflow.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PATH", str(workflow))
    loaded, configured, reason = comfyui_client._load_api_workflow("COMFYUI_IMAGE_WORKFLOW_PATH")
    assert loaded is None
    assert configured is False
    assert "bounded class_type" in reason


def test_comfyui_media_download_enforces_declared_and_actual_size(monkeypatch):
    class FakeResponse:
        def __init__(self, payload, headers):
            self.payload = payload
            self.headers = headers
            self.read_limit = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, limit=-1):
            self.read_limit = limit
            return self.payload[:limit]

    response = FakeResponse(b"123456", {"Content-Length": "6"})
    monkeypatch.setattr(comfyui_client.urllib.request, "urlopen", lambda *a, **k: response)
    try:
        comfyui_client._request_media("http://127.0.0.1/media", 5, 5, "image")
        assert False, "Expected declared oversized response rejection"
    except comfyui_client.ComfyUIUnavailable as exc:
        assert "size limit" in str(exc)
    assert response.read_limit is None

    response = FakeResponse(b"123456", {"Content-Length": "2"})
    monkeypatch.setattr(comfyui_client.urllib.request, "urlopen", lambda *a, **k: response)
    try:
        comfyui_client._request_media("http://127.0.0.1/media", 5, 5, "video")
        assert False, "Expected oversized streamed response rejection"
    except comfyui_client.ComfyUIUnavailable as exc:
        assert "size limit" in str(exc)
    assert response.read_limit == 6

    response = FakeResponse(b"12345", {"Content-Length": "5"})
    monkeypatch.setattr(comfyui_client.urllib.request, "urlopen", lambda *a, **k: response)
    assert comfyui_client._request_media("http://127.0.0.1/media", 5, 5, "image") == b"12345"
    assert response.read_limit == 6


def test_comfyui_image_output_ignores_malformed_nodes_and_entries():
    entry = {"outputs": {
        "1": None,
        "2": {"images": "not-a-list"},
        "3": {"images": [None, "image.png", {"filename": 42},
                          {"filename": "scene.png", "subfolder": "sintu"}]},
    }}
    items = comfyui_client._image_output_items(entry)
    assert len(items) == 1
    assert items[0]["filename"] == "scene.png"


def test_comfyui_image_output_returns_empty_for_malformed_history():
    assert comfyui_client._image_output_items(None) == []
    assert comfyui_client._image_output_items({"outputs": []}) == []


def test_comfyui_media_output_rejects_empty_or_invalid_payloads():
    for payload in (None, "", "not-bytes", b""):
        for media_kind in ("image", "video"):
            try:
                comfyui_client._require_output_bytes(payload, media_kind)
                assert False, "Expected invalid output rejection"
            except comfyui_client.ComfyUIUnavailable as exc:
                assert media_kind in str(exc)
    assert comfyui_client._require_output_bytes(b"valid-media", "image") == b"valid-media"


def test_bundled_sd15_image_workflow_has_connected_generation_pipeline():
    from pathlib import Path

    workflow_path = Path(__file__).resolve().parents[1] / "workflows" / "comfyui" / "sd15_image_api.json"
    workflow = json.loads(workflow_path.read_text(encoding="utf-8"))

    expected_types = {
        "1": "CheckpointLoaderSimple",
        "2": "CLIPTextEncode",
        "3": "CLIPTextEncode",
        "4": "EmptyLatentImage",
        "5": "KSampler",
        "6": "VAEDecode",
        "7": "SaveImage",
    }
    assert {node_id: node["class_type"] for node_id, node in workflow.items()} == expected_types
    assert workflow["1"]["inputs"]["ckpt_name"] == "__SINTU_CHECKPOINT__"
    assert workflow["2"]["inputs"]["text"] == "__SINTU_PROMPT__"
    assert workflow["3"]["inputs"]["text"] == "__SINTU_NEGATIVE__"
    assert workflow["4"]["inputs"]["width"] == "__SINTU_WIDTH__"
    assert workflow["4"]["inputs"]["height"] == "__SINTU_HEIGHT__"
    assert workflow["5"]["inputs"]["model"] == ["1", 0]
    assert workflow["5"]["inputs"]["positive"] == ["2", 0]
    assert workflow["5"]["inputs"]["negative"] == ["3", 0]
    assert workflow["5"]["inputs"]["latent_image"] == ["4", 0]
    assert workflow["6"]["inputs"]["samples"] == ["5", 0]
    assert workflow["7"]["inputs"]["images"] == ["6", 0]


def test_bundled_sd15_workflow_replaces_checkpoint_and_dimensions():
    from pathlib import Path

    workflow_path = Path(__file__).resolve().parents[1] / "workflows" / "comfyui" / "sd15_image_api.json"
    workflow, valid, reason = comfyui_client._load_api_workflow("COMFYUI_IMAGE_WORKFLOW_PATH")
    if not valid:
        raise AssertionError(reason)
    result = comfyui_client._replace_placeholders(
        workflow, "cinematic documentary frame", "bad anatomy", 512, 768, 1234,
        "sd15-realistic.safetensors",
    )
    assert result["1"]["inputs"]["ckpt_name"] == "sd15-realistic.safetensors"
    assert result["2"]["inputs"]["text"] == "cinematic documentary frame"
    assert result["3"]["inputs"]["text"] == "bad anatomy"
    assert result["4"]["inputs"]["width"] == 512
    assert result["4"]["inputs"]["height"] == 768
    assert result["5"]["inputs"]["seed"] == 1234


def test_bundled_sdxl_workflow_is_selectable_and_has_native_sdxl_conditioning(monkeypatch):
    from pathlib import Path

    monkeypatch.delenv("COMFYUI_IMAGE_WORKFLOW_PATH", raising=False)
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PRESET", "sdxl")
    workflow, valid, reason = comfyui_client._load_api_workflow(
        "COMFYUI_IMAGE_WORKFLOW_PATH",
        ("__SINTU_PROMPT__", "__SINTU_NEGATIVE__", "__SINTU_WIDTH__",
         "__SINTU_HEIGHT__", "__SINTU_SEED__", "__SINTU_CHECKPOINT__"),
    )
    assert valid, reason
    assert {node["class_type"] for node in workflow.values()} >= {
        "CheckpointLoaderSimple", "CLIPTextEncodeSDXL", "EmptyLatentImage",
        "KSampler", "VAEDecode", "SaveImage",
    }
    assert workflow["2"]["inputs"]["text_g"] == "__SINTU_PROMPT__"
    assert workflow["2"]["inputs"]["text_l"] == "__SINTU_PROMPT__"
    assert workflow["3"]["inputs"]["text_g"] == "__SINTU_NEGATIVE__"
    assert workflow["5"]["inputs"]["model"] == ["1", 0]
    assert workflow["5"]["inputs"]["positive"] == ["2", 0]
    assert workflow["5"]["inputs"]["negative"] == ["3", 0]
    assert workflow["5"]["inputs"]["latent_image"] == ["4", 0]

    prepared = comfyui_client._replace_placeholders(
        workflow, "cinematic fort at sunrise", "blurry, low detail",
        768, 1360, 9876, "owner-installed-sdxl.safetensors",
    )
    assert prepared["1"]["inputs"]["ckpt_name"] == "owner-installed-sdxl.safetensors"
    assert prepared["2"]["inputs"]["width"] == 768
    assert prepared["2"]["inputs"]["height"] == 1360
    assert prepared["2"]["inputs"]["target_width"] == 768
    assert prepared["2"]["inputs"]["target_height"] == 1360
    assert prepared["2"]["inputs"]["text_g"] == "cinematic fort at sunrise"
    assert prepared["3"]["inputs"]["text_l"] == "blurry, low detail"
    assert prepared["5"]["inputs"]["seed"] == 9876


def test_bundled_sdxl_workflow_file_is_valid_json():
    from pathlib import Path

    workflow_path = (
        Path(__file__).resolve().parents[1] / "workflows" / "comfyui" / "sdxl_image_api.json"
    )
    workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
    assert workflow["2"]["class_type"] == "CLIPTextEncodeSDXL"
    assert workflow["3"]["class_type"] == "CLIPTextEncodeSDXL"


def test_comfyui_rejects_unknown_bundled_image_workflow_preset(monkeypatch):
    monkeypatch.delenv("COMFYUI_IMAGE_WORKFLOW_PATH", raising=False)
    monkeypatch.setenv("COMFYUI_IMAGE_WORKFLOW_PRESET", "not-a-real-preset")
    workflow, configured, reason = comfyui_client._load_api_workflow("COMFYUI_IMAGE_WORKFLOW_PATH")
    assert workflow is None
    assert configured is False
    assert "must be sd15 or sdxl" in reason


def test_reference_image_upload_uses_detected_png_mime_type(tmp_path, monkeypatch):
    from PIL import Image

    image_path = tmp_path / "reference.png"
    Image.new("RGB", (3, 2), (12, 34, 56)).save(image_path, format="PNG")
    captured = {}

    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self, limit):
            return b'{"name":"reference.png","subfolder":""}'

    def fake_urlopen(request, timeout=30):
        captured["request"] = request
        return Response()

    monkeypatch.setattr(comfyui_client.urllib.request, "urlopen", fake_urlopen)
    assert comfyui_client._upload_reference_image("http://127.0.0.1:8188", image_path) == "reference.png"
    request = captured["request"]
    assert request.get_header("Content-type").startswith("multipart/form-data; boundary=")
    assert b"Content-Type: image/png" in request.data
    assert image_path.read_bytes() in request.data


def test_reference_image_upload_rejects_mismatched_extension_before_network(tmp_path, monkeypatch):
    from PIL import Image
    import pytest

    image_path = tmp_path / "reference.jpg"
    Image.new("RGB", (2, 2), (1, 2, 3)).save(image_path, format="PNG")
    monkeypatch.setattr(comfyui_client.urllib.request, "urlopen",
                        lambda *args, **kwargs: pytest.fail("invalid image must not be uploaded"))
    with pytest.raises(comfyui_client.ComfyUIUnavailable, match="format and filename extension"):
        comfyui_client._upload_reference_image("http://127.0.0.1:8188", image_path)


def test_reference_image_upload_rejects_non_image_before_network(tmp_path, monkeypatch):
    import pytest

    image_path = tmp_path / "reference.png"
    image_path.write_bytes(b"not an image")
    monkeypatch.setattr(comfyui_client.urllib.request, "urlopen",
                        lambda *args, **kwargs: pytest.fail("invalid image must not be uploaded"))
    with pytest.raises(comfyui_client.ComfyUIUnavailable, match="not a valid supported image"):
        comfyui_client._upload_reference_image("http://127.0.0.1:8188", image_path)


def test_reference_image_upload_rejects_decompression_bomb_dimensions(tmp_path, monkeypatch):
    import pytest

    image_path = tmp_path / "reference.png"
    image_path.write_bytes(b"placeholder")

    class OversizedImage:
        format = "PNG"
        size = (100_000, 100_000)
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def verify(self):
            pytest.fail("oversized image must be rejected before full decode")

    monkeypatch.setattr(comfyui_client.Image, "open", lambda path: OversizedImage())
    monkeypatch.setattr(comfyui_client.urllib.request, "urlopen",
                        lambda *args, **kwargs: pytest.fail("oversized image must not be uploaded"))
    with pytest.raises(comfyui_client.ComfyUIUnavailable, match="40-megapixel limit"):
        comfyui_client._upload_reference_image("http://127.0.0.1:8188", image_path)


def test_generated_image_validation_rejects_corrupt_and_wrong_sized_artifacts():
    from io import BytesIO
    from PIL import Image
    import pytest

    image_buffer = BytesIO()
    Image.new("RGB", (64, 96), (10, 20, 30)).save(image_buffer, format="PNG")
    valid_png = image_buffer.getvalue()
    assert comfyui_client._validate_generated_image(valid_png, 64, 96) == valid_png
    with pytest.raises(comfyui_client.ComfyUIUnavailable, match="undecodable image"):
        comfyui_client._validate_generated_image(b"not-an-image", 64, 96)
    with pytest.raises(comfyui_client.ComfyUIUnavailable, match="dimensions do not match"):
        comfyui_client._validate_generated_image(valid_png, 96, 64)


def test_reference_consistency_workflow_requires_connected_ipadapter_conditioning():
    valid_workflow = {
        "10": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_REFERENCE_IMAGE__"}},
        "11": {"class_type": "CLIPTextEncode", "inputs": {"text": "__SINTU_PROMPT__"}},
        "12": {"class_type": "IPAdapterApply", "inputs": {
            "image": ["10", 0], "model": ["20", 0], "weight": 0.8,
        }},
        "13": {"class_type": "KSampler", "inputs": {
            "positive": ["11", 0], "model": ["12", 0],
        }},
    }
    assert comfyui_client._reference_conditioning_error(valid_workflow) is None

    disconnected = {
        **valid_workflow,
        "12": {"class_type": "IPAdapterApply", "inputs": {
            "image": ["20", 0], "model": ["20", 0], "weight": 0.8,
        }},
    }
    assert "must feed a connected IPAdapter" in comfyui_client._reference_conditioning_error(disconnected)

    orphaned_conditioner = {
        "10": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_REFERENCE_IMAGE__"}},
        "12": {"class_type": "IPAdapterApply", "inputs": {"image": ["10", 0]}},
        "13": {"class_type": "KSampler", "inputs": {"model": ["20", 0]}},
    }
    assert "downstream generation node" in comfyui_client._reference_conditioning_error(orphaned_conditioner)

    wrong_placeholder = {
        "10": {"class_type": "LoadImage", "inputs": {"image": "fixed-reference.png"}},
        "12": {"class_type": "IPAdapterApply", "inputs": {"image": ["10", 0]}},
    }
    assert "exactly one LoadImage" in comfyui_client._reference_conditioning_error(wrong_placeholder)


def test_reference_consistency_status_rejects_placeholder_only_workflow(tmp_path, monkeypatch):
    workflow_path = tmp_path / "reference.json"
    workflow_path.write_text(json.dumps({
        "10": {"class_type": "CLIPTextEncode", "inputs": {
            "text": "__SINTU_PROMPT__", "reference": "__SINTU_REFERENCE_IMAGE__",
            "width": "__SINTU_WIDTH__", "height": "__SINTU_HEIGHT__",
        }},
    }), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setenv("COMFYUI_IMAGE_CONSISTENCY_WORKFLOW_PATH", str(workflow_path))
    def mock_request(url, data=None, timeout=30):
        if url.endswith("/system_stats"):
            return b'{"system":{}}'
        return b'{"CLIPTextEncode": {}}'
    monkeypatch.setattr(comfyui_client, "_request", mock_request)
    status = comfyui_client.image_consistency_workflow_status()
    assert status["workflow_valid"] is False
    assert status["available"] is False
    assert "LoadImage node" in status["reason"]

def test_reference_conditioned_image_generation_uploads_and_uses_reference(tmp_path, monkeypatch):
    from io import BytesIO
    from PIL import Image

    workflow_path = tmp_path / "reference.json"
    workflow = {
        "10": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_REFERENCE_IMAGE__"}},
        "11": {"class_type": "CLIPTextEncode", "inputs": {"text": "__SINTU_PROMPT__"}},
        "12": {"class_type": "IPAdapterApply", "inputs": {
            "image": ["10", 0], "model": ["20", 0], "weight": 0.8,
        }},
        "13": {"class_type": "KSampler", "inputs": {
            "model": ["12", 0], "positive": ["11", 0],
            "width": "__SINTU_WIDTH__", "height": "__SINTU_HEIGHT__",
        }},
        "14": {"class_type": "SaveImage", "inputs": {"images": ["13", 0]}},
    }
    workflow_path.write_text(json.dumps(workflow), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_IMAGE_CONSISTENCY_WORKFLOW_PATH", str(workflow_path))
    monkeypatch.setattr(comfyui_client, "image_consistency_workflow_status", lambda: {
        "available": True, "base_url": "http://127.0.0.1:8188",
    })
    uploaded = []
    monkeypatch.setattr(comfyui_client, "_upload_reference_image",
                        lambda base, path: uploaded.append((base, path)) or "input/reference.png")
    monkeypatch.setattr(comfyui_client.time, "sleep", lambda *_: None)
    submitted = []

    def request(url, data=None, timeout=30):
        if url.endswith("/prompt"):
            submitted.append(json.loads(data.decode())["prompt"])
            return b'{"prompt_id":"reference-job"}'
        if "/history/" in url:
            return json.dumps({"reference-job": {"outputs": {
                "14": {"images": [{"filename": "consistent.png", "type": "output"}]}
            }}}).encode()
        raise AssertionError(url)

    monkeypatch.setattr(comfyui_client, "_request", request)
    buffer = BytesIO()
    Image.new("RGB", (64, 96), (20, 40, 60)).save(buffer, format="PNG")
    valid_png = buffer.getvalue()
    monkeypatch.setattr(comfyui_client, "_request_media", lambda *args, **kwargs: valid_png)

    reference_path = tmp_path / "reference.jpg"
    reference_path.write_bytes(b"reference-placeholder")
    result = comfyui_client.generate_image_bytes(
        "same character walking through a market", 64, 96,
        timeout_seconds=5, reference_image_path=reference_path,
    )
    assert result == valid_png
    assert uploaded == [("http://127.0.0.1:8188", reference_path)]
    assert submitted[0]["10"]["inputs"]["image"] == "input/reference.png"
    assert submitted[0]["11"]["inputs"]["text"] == "same character walking through a market"
    assert submitted[0]["12"]["inputs"]["image"] == ["10", 0]


def test_image_to_video_workflow_requires_reference_to_reach_conditioning_node():
    workflow = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_IMAGE__"}},
        "2": {"class_type": "WanImageToVideo", "inputs": {
            "image": ["1", 0], "width": "__SINTU_WIDTH__",
            "height": "__SINTU_HEIGHT__", "length": "__SINTU_FRAMES__",
            "fps": "__SINTU_FPS__", "prompt": "__SINTU_PROMPT__",
        }},
        "3": {"class_type": "KSampler", "inputs": {"latent_image": ["2", 0]}},
        "4": {"class_type": "SaveVideo", "inputs": {"images": ["3", 0]}},
    }
    assert comfyui_client._image_to_video_workflow_error(workflow) is None


def test_image_to_video_workflow_rejects_disconnected_reference_image():
    workflow = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_IMAGE__"}},
        "2": {"class_type": "WanImageToVideo", "inputs": {
            "width": "__SINTU_WIDTH__", "height": "__SINTU_HEIGHT__",
            "length": "__SINTU_FRAMES__", "fps": "__SINTU_FPS__",
            "prompt": "__SINTU_PROMPT__",
        }},
    }
    assert "disconnected" in comfyui_client._image_to_video_workflow_error(workflow)


def test_image_to_video_workflow_rejects_missing_load_image_node():
    workflow = {
        "1": {"class_type": "WanImageToVideo", "inputs": {
            "image": "some-file.png", "width": "__SINTU_WIDTH__",
            "height": "__SINTU_HEIGHT__", "length": "__SINTU_FRAMES__",
            "fps": "__SINTU_FPS__", "prompt": "__SINTU_PROMPT__",
        }},
    }
    assert "LoadImage" in comfyui_client._image_to_video_workflow_error(workflow)


def test_image_to_video_workflow_rejects_missing_video_conditioning_node():
    workflow = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_IMAGE__"}},
        "2": {"class_type": "VAEEncode", "inputs": {"pixels": ["1", 0]}},
        "3": {"class_type": "KSampler", "inputs": {"latent_image": ["2", 0]}},
    }
    assert "conditioning node" in comfyui_client._image_to_video_workflow_error(workflow)


def test_image_to_video_status_fails_closed_for_disconnected_reference_graph(tmp_path, monkeypatch):
    workflow = tmp_path / "disconnected-i2v.json"
    workflow.write_text(json.dumps({
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_IMAGE__"}},
        "2": {"class_type": "WanImageToVideo", "inputs": {
            "width": "__SINTU_WIDTH__", "height": "__SINTU_HEIGHT__",
            "length": "__SINTU_FRAMES__", "fps": "__SINTU_FPS__",
            "prompt": "__SINTU_PROMPT__",
        }},
    }), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setenv("COMFYUI_IMAGE_TO_VIDEO_WORKFLOW_PATH", str(workflow))
    monkeypatch.setattr(comfyui_client, "_request", mock_comfy_request)

    status = comfyui_client.image_to_video_workflow_status()

    assert status["server_reachable"] is True
    assert status["workflow_configured"] is True
    assert status["workflow_valid"] is False
    assert status["available"] is False
    assert "disconnected" in status["reason"]


def test_comfyui_rejects_local_urls_with_credentials_paths_or_query(monkeypatch):
    for value in (
        "http://user@127.0.0.1:8188",
        "http://127.0.0.1:8188/private",
        "http://127.0.0.1:8188?token=secret",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:8188#fragment",
    ):
        monkeypatch.setenv("COMFYUI_BASE_URL", value)
        try:
            comfyui_client._base_url()
        except comfyui_client.ComfyUIUnavailable as exc:
            assert "plain local HTTP" in str(exc)
        else:
            raise AssertionError(f"unsafe ComfyUI URL accepted: {value}")


def test_comfyui_accepts_plain_local_url_with_optional_port(monkeypatch):
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://localhost:8188/")
    assert comfyui_client._base_url() == "http://localhost:8188"


def test_i2v_workflow_requires_output_from_the_same_reference_conditioned_branch():
    valid = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_IMAGE__"}},
        "2": {"class_type": "WanImageToVideo", "inputs": {"image": ["1", 0]}},
        "3": {"class_type": "SaveVideo", "inputs": {"video": ["2", 0]}},
    }
    assert comfyui_client._image_to_video_workflow_error(valid) is None

    disconnected_output = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_IMAGE__"}},
        "2": {"class_type": "WanImageToVideo", "inputs": {"image": ["1", 0]}},
        "3": {"class_type": "WanImageToVideo", "inputs": {"image": ["9", 0]}},
        "4": {"class_type": "SaveVideo", "inputs": {"video": ["3", 0]}},
        "9": {"class_type": "EmptyImage", "inputs": {}},
    }
    error = comfyui_client._image_to_video_workflow_error(disconnected_output)
    assert error is not None
    assert "same" in error or "reference-conditioned" in error


def test_i2v_rejects_reference_connected_only_to_unrelated_mask_input():
    workflow = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_IMAGE__"}},
        "2": {"class_type": "EmptyImage", "inputs": {}},
        "3": {"class_type": "WanImageToVideo", "inputs": {
            "mask": ["1", 0], "image": ["2", 0],
        }},
        "4": {"class_type": "SaveVideo", "inputs": {"video": ["3", 0]}},
    }
    error = comfyui_client._image_to_video_workflow_error(workflow)
    assert error is not None
    assert "image, start_image" in error
