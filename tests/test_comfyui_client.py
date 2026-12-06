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
    def fake_media(url, timeout, max_bytes, media_kind):
        assert "/view?" in url and "scene.png" in url
        assert media_kind == "image"
        return b"realistic-png-test-bytes"
    monkeypatch.setattr(comfyui_client, "_request_media", fake_media)
    result = comfyui_client.generate_image_bytes("A cinematic forest", 768, 1360, timeout_seconds=5)
    assert result == b"realistic-png-test-bytes"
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


def test_bundled_sdxl_cinematic_workflow_loads_without_manual_path(monkeypatch):
    monkeypatch.delenv("COMFYUI_IMAGE_WORKFLOW_PATH", raising=False)
    workflow, configured, reason = comfyui_client._load_api_workflow(
        "COMFYUI_IMAGE_WORKFLOW_PATH",
        ("__SINTU_PROMPT__", "__SINTU_WIDTH__", "__SINTU_HEIGHT__",
         "__SINTU_NEGATIVE__", "__SINTU_SEED__", "__SINTU_CHECKPOINT__"),
    )
    assert configured is True
    assert reason is None
    assert workflow["1"]["class_type"] == "CheckpointLoaderSimple"
    assert workflow["1"]["inputs"]["ckpt_name"] == "__SINTU_CHECKPOINT__"
    assert workflow["2"]["class_type"] == "CLIPTextEncodeSDXL"
    assert workflow["3"]["class_type"] == "CLIPTextEncodeSDXL"
    assert workflow["2"]["inputs"]["text_g"] == "__SINTU_PROMPT__"
    assert workflow["2"]["inputs"]["text_l"] == "__SINTU_PROMPT__"
    assert workflow["2"]["inputs"]["target_width"] == "__SINTU_WIDTH__"
    assert workflow["5"]["class_type"] == "KSampler"
    assert workflow["7"]["class_type"] == "SaveImage"


def test_bundled_workflow_requires_explicit_checkpoint_even_when_models_are_installed(monkeypatch):
    monkeypatch.delenv("COMFYUI_IMAGE_WORKFLOW_PATH", raising=False)
    monkeypatch.delenv("COMFYUI_IMAGE_CHECKPOINT", raising=False)
    def request(url, data=None, timeout=30):
        if url.endswith("/system_stats"):
            return b'{"system":{}}'
        return json.dumps({
            "CheckpointLoaderSimple": {"input": {"required": {
                "ckpt_name": ["COMBO", {"options": ["first.safetensors", "second.safetensors"]}]
            }}},
            "CLIPTextEncodeSDXL": {}, "EmptyLatentImage": {}, "KSampler": {},
            "VAEDecode": {}, "SaveImage": {},
        }).encode()
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setattr(comfyui_client, "_request", request)
    status = comfyui_client.image_workflow_status()
    assert status["available"] is False
    assert status["selected_checkpoint"] is None
    assert "COMFYUI_IMAGE_CHECKPOINT" in status["missing_models"][0]["configured"]


def test_bundled_workflow_accepts_explicit_installed_checkpoint(monkeypatch):
    monkeypatch.delenv("COMFYUI_IMAGE_WORKFLOW_PATH", raising=False)
    monkeypatch.setenv("COMFYUI_IMAGE_CHECKPOINT", "second.safetensors")
    def request(url, data=None, timeout=30):
        if url.endswith("/system_stats"):
            return b'{"system":{}}'
        return json.dumps({
            "CheckpointLoaderSimple": {"input": {"required": {
                "ckpt_name": ["COMBO", {"options": ["first.safetensors", "second.safetensors"]}]
            }}},
            "CLIPTextEncodeSDXL": {}, "EmptyLatentImage": {}, "KSampler": {},
            "VAEDecode": {}, "SaveImage": {},
        }).encode()
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setattr(comfyui_client, "_request", request)
    status = comfyui_client.image_workflow_status()
    assert status["available"] is True
    assert status["selected_checkpoint"] == "second.safetensors"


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
            "CLIPTextEncodeSDXL": {}, "EmptyLatentImage": {}, "KSampler": {},
            "VAEDecode": {}, "SaveImage": {},
        }).encode()
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setattr(comfyui_client, "_request", request)
    status = comfyui_client.image_workflow_status()
    assert status["available"] is False
    assert "COMFYUI_IMAGE_CHECKPOINT" in status["missing_models"][0]["configured"]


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
    def fake_media(url, timeout, max_bytes, media_kind):
        assert "/view?" in url and "result.png" in url
        assert media_kind == "image"
        return b"png-bytes"
    monkeypatch.setattr(comfyui_client, "_request_media", fake_media)
    assert comfyui_client.generate_image_bytes("A fort at sunrise", 768, 1360, timeout_seconds=5) == b"png-bytes"
    assert submitted[0]["1"]["inputs"]["ckpt_name"] == "verified.safetensors"
    assert submitted[0]["4"]["inputs"]["width"] == 768
    assert submitted[0]["4"]["inputs"]["height"] == 1360
    assert submitted[0]["2"]["inputs"]["text_g"] == "A fort at sunrise"
    assert submitted[0]["2"]["inputs"]["text_l"] == "A fort at sunrise"
    assert submitted[0]["2"]["inputs"]["target_width"] == 768
    assert submitted[0]["2"]["inputs"]["target_height"] == 1360

    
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
            "CLIPTextEncodeSDXL": {}, "EmptyLatentImage": {}, "KSampler": {},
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


def test_comfyui_generation_rejects_invalid_seed_before_server_probe(monkeypatch):
    import pytest

    def unexpected_probe():
        raise AssertionError("invalid seed must be rejected before contacting ComfyUI")

    monkeypatch.setattr(comfyui_client, "image_workflow_status", unexpected_probe)
    for seed in (True, -1, 2**31, "123"):
        with pytest.raises(comfyui_client.ComfyUIUnavailable, match="seed"):
            comfyui_client.generate_image_bytes("A documentary scene", 768, 1360, seed=seed)


def test_comfyui_reference_placeholder_is_replaced_with_uploaded_name():
    workflow = {"1": {"inputs": {"image": "__SINTU_REFERENCE_IMAGE__"}}}
    result = comfyui_client._replace_placeholders(
        workflow, "prompt", "negative", 768, 1360, 123, "model.safetensors",
        "sintu-reference-abc.jpg",
    )
    assert result["1"]["inputs"]["image"] == "sintu-reference-abc.jpg"


def test_comfyui_reference_upload_uses_private_input_multipart(monkeypatch):
    class FakeResponse:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self, limit=-1):
            return b'{"name":"sintu-reference-test.jpg","subfolder":"","type":"input"}'

    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["content_type"] = request.headers["Content-type"]
        captured["body"] = request.data
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(comfyui_client.urllib.request, "urlopen", fake_urlopen)
    uploaded = comfyui_client._upload_reference_image("http://127.0.0.1:8188", b"jpeg-data")
    assert uploaded == "sintu-reference-test.jpg"
    assert captured["url"].endswith("/upload/image")
    assert captured["content_type"].startswith("multipart/form-data; boundary=")
    assert b'name="image"' in captured["body"]
    assert b'name="type"' in captured["body"] and b"input" in captured["body"]
    assert b"jpeg-data" in captured["body"]
    assert b"\\r\\n" in captured["body"]


def test_reference_workflow_must_declare_reference_image_placeholder(tmp_path):
    workflow = tmp_path / "reference.json"
    data = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "not-a-reference"}},
        "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
    }
    workflow.write_text(json.dumps(data), encoding="utf-8")
    loaded, valid, reason = comfyui_client._load_api_workflow(
        "COMFYUI_IMAGE_WORKFLOW_PATH", ("__SINTU_REFERENCE_IMAGE__",)
    )
    assert loaded is None
    assert valid is False
    assert "__SINTU_REFERENCE_IMAGE__" in reason


def test_reference_upload_rejects_comfyui_subfolder_paths(monkeypatch):
    import pytest

    class FakeResponse:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self, limit=-1):
            return b'{"name":"reference.jpg","subfolder":"../outside","type":"input"}'

    monkeypatch.setattr(
        comfyui_client.urllib.request, "urlopen",
        lambda *args, **kwargs: FakeResponse(),
    )
    with pytest.raises(comfyui_client.ComfyUIUnavailable, match="invalid reference-image upload path"):
        comfyui_client._upload_reference_image("http://127.0.0.1:8188", b"jpeg-data")


def test_reference_workflow_requires_loadimage_path_to_sampler():
    connected = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_REFERENCE_IMAGE__"}},
        "2": {"class_type": "IPAdapterApply", "inputs": {"image": ["1", 0], "model": ["3", 0]}},
        "3": {"class_type": "CheckpointLoaderSimple", "inputs": {}},
        "4": {"class_type": "KSampler", "inputs": {"model": ["2", 0]}},
    }
    disconnected = {
        **connected,
        "2": {"class_type": "IPAdapterApply", "inputs": {"image": "unused", "model": ["3", 0]}},
        "4": {"class_type": "KSampler", "inputs": {"model": ["3", 0]}},
    }
    assert comfyui_client._workflow_has_reference_conditioning_path(connected) is True
    assert comfyui_client._workflow_has_reference_conditioning_path(disconnected) is False


def test_comfyui_reference_generation_uploads_and_executes_conditioning_workflow(monkeypatch):
    workflow = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_REFERENCE_IMAGE__"}},
        "2": {"class_type": "IPAdapterApply", "inputs": {"image": ["1", 0]}},
        "3": {"class_type": "KSampler", "inputs": {
            "model": ["2", 0], "positive": "__SINTU_PROMPT__",
            "width": "__SINTU_WIDTH__", "height": "__SINTU_HEIGHT__",
            "seed": "__SINTU_SEED__",
        }},
        "4": {"class_type": "SaveImage", "inputs": {"images": ["3", 0]}},
    }
    monkeypatch.setattr(comfyui_client, "image_workflow_status", lambda: {
        "available": True, "reference_image_supported": True,
        "base_url": "http://127.0.0.1:8188", "selected_checkpoint": "test.safetensors",
    })
    monkeypatch.setattr(
        comfyui_client, "_load_api_workflow",
        lambda *args, **kwargs: (workflow, True, None),
    )
    uploaded = []
    monkeypatch.setattr(
        comfyui_client, "_upload_reference_image",
        lambda base, raw: uploaded.append((base, raw)) or "sintu-reference-test.jpg",
    )
    submitted = {}

    def fake_request(url, data=None, timeout=30):
        if url.endswith("/prompt"):
            submitted.update(json.loads(data)["prompt"])
            return b'{"prompt_id":"reference-job"}'
        if url.endswith("/history/reference-job"):
            return b'{"reference-job":{"outputs":{"4":{"images":[{"filename":"out.png","type":"output"}]}}}}'
        raise AssertionError("Unexpected ComfyUI request: " + url)

    monkeypatch.setattr(comfyui_client, "_request", fake_request)
    monkeypatch.setattr(comfyui_client, "_request_media", lambda *args, **kwargs: b"generated-image")
    monkeypatch.setattr(comfyui_client.time, "sleep", lambda seconds: None)

    result, metadata = comfyui_client.generate_image_bytes(
        "cinematic character scene", 768, 1360, seed=123,
        return_metadata=True, reference_image=b"managed-reference-jpeg",
    )
    assert result == b"generated-image"
    assert uploaded == [("http://127.0.0.1:8188", b"managed-reference-jpeg")]
    assert submitted["1"]["inputs"]["image"] == "sintu-reference-test.jpg"
    assert submitted["3"]["inputs"]["positive"] == "cinematic character scene"
    assert metadata["reference_image"] is True
    assert metadata["seed"] == 123
