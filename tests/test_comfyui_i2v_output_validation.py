from app.comfyui_client import _image_to_video_workflow_error


def _workflow(*, reference_connected=True, output_connected=True, include_output=True):
    workflow = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_IMAGE__"}},
        "2": {
            "class_type": "WanImageToVideo",
            "inputs": {"image": ["1" if reference_connected else "4", 0]},
        },
        "3": {
            "class_type": "SaveVideo",
            "inputs": {"video": ["2" if output_connected else "1", 0]},
        },
    }
    if not include_output:
        workflow.pop("3")
    workflow["4"] = {"class_type": "EmptyImage", "inputs": {}}
    return workflow


def test_i2v_workflow_requires_reference_image_to_conditioning_connection():
    error = _image_to_video_workflow_error(_workflow(reference_connected=False))
    assert error and "disconnected from the uploaded reference image" in error


def test_i2v_workflow_requires_video_file_output_node():
    error = _image_to_video_workflow_error(_workflow(include_output=False))
    assert error and "video file output node" in error


def test_i2v_workflow_requires_output_connected_after_conditioning():
    error = _image_to_video_workflow_error(_workflow(output_connected=False))
    assert error and "not connected downstream" in error


def test_i2v_workflow_accepts_reference_conditioning_and_connected_mp4_output():
    assert _image_to_video_workflow_error(_workflow()) is None
