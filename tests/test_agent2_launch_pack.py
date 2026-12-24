"""Focused tests for Agent 2 Launch Pack serialization."""
from app.automation_engines import build_agent2_launch_pack


def test_agent2_launch_pack_uses_persisted_outputs_and_does_not_invent_mp4():
    run = {
        "id": "run-123", "topic": "भारतीय इतिहास", "status": "completed",
        "result": {"deliverables": {
            "SEO Specialist": "भारत का इतिहास: अनसुने तथ्य",
            "Script Writer": "यह हिंदी स्क्रिप्ट का सार है।",
            "Thumbnail Designer": "प्राचीन भारत का सिनेमैटिक दृश्य",
        }, "reviewer_reports": {"Copyright Reviewer": {"decision": "PASS"}}},
        "steps": [{"step_type": "builder", "status": "completed"},
                  {"step_type": "checker", "status": "pass"}],
    }
    pack = build_agent2_launch_pack(run)
    assert pack["youtube_seo_title"] == "भारत का इतिहास: अनसुने तथ्य"
    assert pack["hindi_script_summary"] == "यह हिंदी स्क्रिप्ट का सार है।"
    assert pack["qa_report"]["passed_checker_steps"] == 1
    assert pack["final_mp4"] == {"video_id": None, "url": None, "available": False}
    assert pack["youtube_publish_approval_required"] is True


def test_agent2_launch_pack_exposes_verified_video_url():
    run = {
        "id": "run-video", "topic": "इतिहास", "status": "completed",
        "result": {"render": {"video_id": "a" * 32, "url": "/api/videos/" + "a" * 32}},
        "steps": [],
    }
    pack = build_agent2_launch_pack(run)
    assert pack["video_url"] == "/api/videos/" + "a" * 32
    assert pack["final_mp4"]["available"] is True
