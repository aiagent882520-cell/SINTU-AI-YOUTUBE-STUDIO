import importlib.util
import re
from pathlib import Path

import pytest
from datetime import datetime, timedelta, timezone


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "github_termux_relay", ROOT / "scripts" / "github_termux_relay.py"
)
relay = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(relay)


def test_issue_payload_accepts_json_command_followed_by_markdown_instructions():
    payload = relay.parse_issue_payload(
        '{"action":"git_pull_ff_only"}\n\nRun the safe fast-forward-only update. Do not reset or stash.'
    )
    assert payload == {"action": "git_pull_ff_only"}


def test_issue_payload_rejects_non_object_and_invalid_json():
    with pytest.raises(ValueError, match="JSON object"):
        relay.parse_issue_payload('["git_status"]')
    with pytest.raises(Exception):
        relay.parse_issue_payload('not-json\nextra text')


def test_relay_accepts_only_allowlisted_fixed_commands(monkeypatch):
    monkeypatch.setattr(relay, "AUTOMATION_ONLY", False)
    assert relay.command_for("git_status", []) == ["git", "status", "--short", "--branch"]
    assert relay.command_for("engine_probe", {})[-1:] == ["scripts/engine_probe.py"]
    assert relay.command_for("safe_optional_install", {}) == ["bash", "scripts/termux_safe_optional_install.sh"]
    assert relay.command_for("operational_readiness", {})[-2:] == [
        "scripts/operational_readiness.py", "--json"
    ]
    assert relay.command_for("full_self_test", {"topic": "नमस्ते"})[-2:] == [
        "--topic", "नमस्ते"
    ]
    assert relay.command_for("full_studio_e2e", {"topic": "भारत"})[-2:] == [
        "--topic", "भारत"
    ]
    assert relay.command_for("full_studio_e2e", {})[-2:] == [
        "--topic", "भारत के प्राचीन किले में सुबह का सिनेमाई दृश्य"
    ]
    assert relay.command_for("phase2_documentary_e2e", {})[-4:] == [
        "--topic", "भारत के 5 सबसे रहस्यमय प्राचीन मंदिर", "--visual-style", "2d"
    ]
    assert relay.command_for("phase2_documentary_e2e", {"topic": "मंदिर", "visual_style": "3d"})[-2:] == [
        "--visual-style", "3d"
    ]


@pytest.mark.parametrize("action", ["shell", "exec", "bash", "python -c", ""])
def test_relay_rejects_arbitrary_actions(action):
    with pytest.raises(ValueError, match="allowlist"):
        relay.command_for(action, {})


@pytest.mark.parametrize("test_path", [
    "/tmp/evil.py", "../evil.py", "tests/../evil.py",
    "app/main.py", "tests/subdir/test.py", "tests/not-real.py",
])
def test_relay_rejects_unapproved_test_paths(test_path):
    with pytest.raises(ValueError, match="test_path"):
        relay.command_for("run_tests", {"test_path": test_path})


def test_relay_rejects_unbounded_or_invalid_topics(monkeypatch):
    monkeypatch.setattr(relay, "AUTOMATION_ONLY", False)
    with pytest.raises(ValueError, match="topic"):
        relay.command_for("offline_video_e2e", {"topic": "x" * 301})
    with pytest.raises(ValueError, match="topic"):
        relay.command_for("full_self_test", {"topic": "   "})
    with pytest.raises(ValueError, match="topic"):
        relay.command_for("full_studio_e2e", {"topic": "x" * 301})



def test_relay_rejects_extra_payload_fields():
    issue_body = {"action": "git_status", "command": "rm -rf /"}
    assert set(issue_body) - {"action", "topic", "test_path", "visual_style"} == {"command"}


def test_relay_repository_and_actor_are_scoped_to_project_owner():
    assert relay.REPOSITORY == "aiagent882520-cell/SINTU-AI-YOUTUBE-STUDIO"
    assert relay.ALLOWED_ACTOR == "aiagent882520-cell"



def test_relay_requeues_stale_claim_after_worker_crash():
    class FakeGitHub(relay.GitHub):
        def __init__(self):
            self.updates = []
            self.comments = []

        def request(self, method, path, payload=None):
            if method == "GET" and "labels=sintu-command-running" in path:
                stale = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
                return [{
                    "number": 42,
                    "title": "SINTU-CMD: full_self_test",
                    "updated_at": stale,
                    "user": {"login": relay.ALLOWED_ACTOR},
                }]
            if method == "GET" and "labels=sintu-command-queued" in path:
                return [{
                    "number": 42,
                    "title": "SINTU-CMD: full_self_test",
                    "user": {"login": relay.ALLOWED_ACTOR},
                }]
            raise AssertionError(f"Unexpected GitHub API request: {method} {path}")

        def update_issue(self, number, **fields):
            self.updates.append((number, fields))

        def comment(self, number, body):
            self.comments.append((number, body))

    github = FakeGitHub()
    pending = github.pending()
    assert [issue["number"] for issue in pending] == [42]
    assert github.updates == [(42, {"labels": [relay.QUEUED_LABEL]})]
    assert "Recovered stale claim" in github.comments[0][1]



def test_relay_rejects_payload_fields_for_wrong_action(monkeypatch):
    monkeypatch.setattr(relay, "AUTOMATION_ONLY", False)
    with pytest.raises(ValueError, match="Payload fields"):
        relay.command_for("git_status", {"topic": "ignored"})
    with pytest.raises(ValueError, match="Payload fields"):
        relay.command_for("run_tests", {"topic": "wrong-field"})
    with pytest.raises(ValueError, match="Payload fields"):
        relay.command_for("offline_video_e2e", {"test_path": "tests/test_ai_brain.py"})


def test_relay_pauses_video_production_in_automation_only_mode(monkeypatch):
    monkeypatch.setattr(relay, "AUTOMATION_ONLY", True)
    for action in ("offline_video_e2e", "full_self_test", "full_studio_e2e", "media_repair"):
        with pytest.raises(ValueError, match="paused"):
            relay.command_for(action, {})


def test_relay_maps_device_maintenance_actions_to_fixed_commands(monkeypatch):
    monkeypatch.setattr(relay, "AUTOMATION_ONLY", True)
    assert relay.command_for("restart_services", {}) == ["bash", "scripts/start_services.sh"]
    with pytest.raises(ValueError, match="paused"):
        relay.command_for("media_repair", {})
    monkeypatch.setattr(relay, "AUTOMATION_ONLY", False)
    assert relay.command_for("media_repair", {}) == [
        relay.PYTHON, "scripts/repair_media.py", "--apply", "--json"
    ]


def test_relay_does_not_expose_public_youtube_publish_as_a_worker_action():
    import pytest
    with pytest.raises(ValueError, match="allowlist"):
        relay.command_for("youtube_publish", {})


def test_relay_maps_read_only_media_forensics_to_fixed_script():
    assert relay.command_for("media_forensics", {}) == [
        relay.PYTHON, "scripts/media_forensics.py", "--json"
    ]


def test_relay_maps_watchdog_recovery_test_to_fixed_script():
    assert relay.command_for("watchdog_recovery_test", {}) == [
        relay.PYTHON, "scripts/watchdog_recovery_test.py", "--json"
    ]


def test_relay_defers_restart_until_other_queued_jobs_are_drained(monkeypatch):
    processed = []

    def fake_process_issue(github, issue):
        processed.append(issue["number"])
        return issue["number"] == 1

    monkeypatch.setattr(relay, "process_issue", fake_process_issue)
    issues = [
        {"number": 1, "body": '{"action":"restart_services"}\nRestart only after all queued work is drained.'},
        {"number": 2, "body": '{"action":"run_tests"}'},
        {"number": 3, "body": '{"action":"media_forensics"}'},
    ]

    assert relay.process_pending(None, issues) is True
    assert processed == [2, 3, 1]


def test_relay_exits_after_scheduled_restart_when_result_ack_fails(monkeypatch):
    import subprocess

    class BrokenGitHub:
        def update_issue(self, number, **fields):
            if fields.get("labels") == [relay.RUNNING_LABEL]:
                return
            raise RuntimeError("temporary GitHub outage")

        def comment(self, number, body):
            if body.startswith("🤖"):
                return
            raise RuntimeError("temporary GitHub outage")

    monkeypatch.setattr(
        relay.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, "restart scheduled", ""),
    )
    issue = {"number": 77, "body": '{"action":"restart_services"}'}

    assert relay.process_issue(BrokenGitHub(), issue) is True


def test_relay_returns_queued_jobs_in_oldest_first_order():
    class FakeGitHub(relay.GitHub):
        def __init__(self):
            self.urls = []

        def request(self, method, path, payload=None):
            self.urls.append(path)
            if "labels=sintu-command-running" in path:
                return []
            if "labels=sintu-command-queued" in path:
                # Simulate GitHub's default newest-first API response.
                return [
                    {"number": 140, "created_at": "2026-11-18T09:54:20Z",
                     "title": "SINTU-CMD: media_forensics",
                     "user": {"login": relay.ALLOWED_ACTOR}},
                    {"number": 139, "created_at": "2026-11-18T09:53:35Z",
                     "title": "SINTU-CMD: run_tests",
                     "user": {"login": relay.ALLOWED_ACTOR}},
                    {"number": 137, "created_at": "2026-11-18T09:53:26Z",
                     "title": "SINTU-CMD: git_pull_ff_only",
                     "user": {"login": relay.ALLOWED_ACTOR}},
                ]
            raise AssertionError(f"Unexpected request: {method} {path}")

    github = FakeGitHub()
    pending = github.pending()
    assert [issue["number"] for issue in pending] == [137, 139, 140]
    queued_url = next(url for url in github.urls if "labels=sintu-command-queued" in url)
    assert "sort=created" in queued_url
    assert "direction=asc" in queued_url


def test_relay_preserves_compact_forensic_footer_with_20k_output_limit(monkeypatch):
    import subprocess

    class FakeGitHub:
        def __init__(self):
            self.comments = []
            self.updates = []

        def update_issue(self, number, **fields):
            self.updates.append((number, fields))

        def comment(self, number, body):
            self.comments.append(body)

    footer = "SINTU_FORENSICS_SUMMARY={\"status\":\"READ_ONLY_FORENSICS\"}"
    stdout = ("x" * 9000) + footer
    monkeypatch.setattr(
        relay.subprocess, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, stdout, ""),
    )
    github = FakeGitHub()
    issue = {"number": 145, "body": '{"action":"git_status"}'}
    assert relay.process_issue(github, issue) is False
    assert footer in github.comments[-1]
    assert len(github.comments[-1]) > 9000


def test_termux_action_allowlists_and_fixed_command_mappings_stay_in_sync(monkeypatch):
    from app.termux_bridge import ALLOWED_ACTIONS
    from scripts import termux_bridge_worker as worker

    monkeypatch.setattr(relay, "AUTOMATION_ONLY", False)
    monkeypatch.setattr(worker, "AUTOMATION_ONLY", False)
    monkeypatch.setattr(relay, "ensure_clean_checkout_for_fast_forward", lambda: None)
    assert relay.ACTIONS == ALLOWED_ACTIONS
    for action in sorted(ALLOWED_ACTIONS):
        assert relay.command_for(action, {})
        assert worker.command_for({"action": action, "payload": {}})


@pytest.mark.parametrize(("number", "body", "expected_error"), [
    (
        39,
        '{"action":"full_project_task","priority":"high","goals":[]}',
        "Issue body must be JSON with only action, topic, test_path, and visual_style fields.",
    ),
    (
        40,
        '{"action":"full_self_test","topic":"fix failures","test_path":"tests"}',
        "Payload fields are not valid for this action.",
    ),
    (
        41,
        '{"action":"full_project_task","topic":"integration audit","test_path":"tests"}',
        "Action is not on the SINTU allowlist.",
    ),
])
def test_process_issue_rejects_failed_command_issue_shapes_without_execution(
    monkeypatch, number, body, expected_error
):
    class FakeGitHub:
        def __init__(self):
            self.comments = []
            self.updates = []

        def update_issue(self, issue_number, **fields):
            self.updates.append((issue_number, fields))

        def comment(self, issue_number, message):
            self.comments.append((issue_number, message))

    def forbidden_execution(*args, **kwargs):
        raise AssertionError("Invalid issue payload must never reach subprocess execution")

    monkeypatch.setattr(relay, "AUTOMATION_ONLY", False)
    monkeypatch.setattr(relay.subprocess, "run", forbidden_execution)
    github = FakeGitHub()
    issue = {"number": number, "body": body}

    assert relay.process_issue(github, issue) is False
    assert expected_error in github.comments[-1][1]
    assert github.updates[0] == (number, {"labels": [relay.RUNNING_LABEL]})
    assert github.updates[-1] == (
        number, {"state": "closed", "labels": [relay.FAILED_LABEL]}
    )

def test_relay_maps_main_worktree_tests_to_isolated_runner():
    assert relay.command_for("main_worktree_tests", {}) == [
        relay.PYTHON, "scripts/termux_main_worktree_tests.py"
    ]

def test_documented_issue_action_allowlist_matches_runtime_and_openapi():
    from app.termux_bridge import ALLOWED_ACTIONS

    bridge_doc = (ROOT / "docs" / "CHATGPT_TERMUX_BRIDGE.md").read_text(encoding="utf-8")
    section = bridge_doc.split("Allowed actions (exactly):", 1)[1].split("\n\n", 1)[0]
    documented = set(re.findall(r"`([^`]+)`", section))
    assert documented == ALLOWED_ACTIONS
    assert f"{len(ALLOWED_ACTIONS)} fixed actions" in bridge_doc

    openapi = (ROOT / "docs" / "CHATGPT_TERMUX_BRIDGE_OPENAPI.yaml").read_text(encoding="utf-8")
    match = re.search(r"enum:\s*\[(.*?)\]", openapi, re.DOTALL)
    assert match is not None
    documented_openapi = {item.strip() for item in match.group(1).split(",")}
    assert documented_openapi == ALLOWED_ACTIONS


def test_github_queue_get_retries_transient_transport_failures(monkeypatch):
    attempts = []
    delays = []

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return b"[]"

    def flaky_urlopen(request, timeout):
        attempts.append((request.full_url, timeout))
        if len(attempts) < 3:
            raise relay.urllib.error.URLError(
                OSError(7, "No address associated with hostname")
            )
        return FakeResponse()

    monkeypatch.setattr(relay.urllib.request, "urlopen", flaky_urlopen)
    monkeypatch.setattr(relay.time, "sleep", delays.append)

    result = relay.GitHub("test-token").request("GET", "/issues?state=open")

    assert result == []
    assert len(attempts) == 3
    assert delays == [0.5, 1.0]


def test_github_mutating_requests_are_not_retried_after_transport_failure(monkeypatch):
    attempts = []

    def failing_urlopen(_request, timeout):
        attempts.append(timeout)
        raise relay.urllib.error.URLError(
            OSError(104, "Connection reset by peer")
        )

    monkeypatch.setattr(relay.urllib.request, "urlopen", failing_urlopen)

    with pytest.raises(RuntimeError, match="transport error after 1 attempt"):
        relay.GitHub("test-token").request(
            "POST", "/issues/123/comments", {"body": "test"}
        )

    assert attempts == [25]


def test_fast_forward_update_refuses_unexpected_local_changes(monkeypatch):
    import subprocess

    monkeypatch.setattr(
        relay.subprocess, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, " M app/main.py\n?? owner.db", ""
        ),
    )
    with pytest.raises(RuntimeError, match="unexpected local changes"):
        relay.ensure_clean_checkout_for_fast_forward()


def test_fast_forward_update_preserves_known_runtime_data_files(monkeypatch):
    import subprocess

    runtime_files = (
        "?? flow_auto_imported.json\n"
        "?? flow_auto_pending.json\n"
        "?? production_runtime.sqlite3\n"
        "?? sintu_termux_bridge.sqlite3"
    )
    monkeypatch.setattr(
        relay.subprocess, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, runtime_files, ""
        ),
    )
    relay.ensure_clean_checkout_for_fast_forward()


def test_fast_forward_update_fails_closed_when_git_status_fails(monkeypatch):
    import subprocess

    monkeypatch.setattr(
        relay.subprocess, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 128, "fatal: bad repository", ""
        ),
    )
    with pytest.raises(RuntimeError, match="refusing fast-forward update"):
        relay.ensure_clean_checkout_for_fast_forward()


def test_relay_maps_legacy_media_forensics_to_fixed_data_only_checkout():
    command = relay.command_for("media_forensics_legacy", {})
    assert command[:3] == [relay.PYTHON, "scripts/media_forensics.py", "--json"]
    assert command[3:] == [
        "--data-dir", str(Path.home() / "SINTU-AI-YOUTUBE-STUDIO")
    ]
