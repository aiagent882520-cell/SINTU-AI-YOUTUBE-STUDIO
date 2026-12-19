#!/usr/bin/env python3
"""GitHub Issues relay: ChatGPT queues allowlisted jobs; Termux executes them locally.

The GitHub connector is the cloud-side mailbox. No public tunnel or arbitrary
shell endpoint is needed. Only issues authored by the configured owner and
bearing the queue label are accepted.
"""
from __future__ import annotations

import argparse
import fcntl
import json
from datetime import datetime, timedelta, timezone
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

REPOSITORY = os.getenv("SINTU_GITHUB_REPOSITORY", "aiagent882520-cell/SINTU-AI-YOUTUBE-STUDIO")
ALLOWED_ACTOR = os.getenv("SINTU_GITHUB_ALLOWED_ACTOR", REPOSITORY.split("/", 1)[0]).lower()
QUEUED_LABEL = "sintu-command-queued"
RUNNING_LABEL = "sintu-command-running"
DONE_LABEL = "sintu-command-done"
FAILED_LABEL = "sintu-command-failed"
MAX_ISSUE_OUTPUT_CHARS = 20_000
PYTHON = str(ROOT / ".venv" / "bin" / "python")
if not Path(PYTHON).exists():
    PYTHON = sys.executable
AUTOMATION_ONLY = os.getenv("SINTU_AUTOMATION_ONLY", "true").strip().lower() in {"1", "true", "yes", "on"}
PRODUCTION_ACTIONS = {"offline_video_e2e", "full_self_test", "full_studio_e2e"}
AUTOMATION_PAUSED_ACTIONS = PRODUCTION_ACTIONS | {"media_repair"}
ACTIONS = {
    "git_status", "git_pull_ff_only", "run_tests", "main_worktree_tests", "compile_check", "automation_self_test",
    "health_audit", "operational_readiness", "live_preflight", "engine_probe",
    "safe_optional_install",
    "restart_services", "media_repair", "media_forensics", "media_forensics_legacy", "watchdog_recovery_test",
    "offline_video_e2e", "full_self_test", "full_studio_e2e",
    # Explicit local-only documentary acceptance; no YouTube upload or publishing.
    "phase2_documentary_e2e",
}

HEARTBEAT_PATH = Path.home() / ".sintu" / "github-relay.heartbeat"


def write_relay_heartbeat(path: Path | None = None) -> None:
    """Atomically record a successful GitHub queue poll without storing credentials."""
    target = path or HEARTBEAT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    temporary.write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")
    os.replace(temporary, target)


def github_token() -> str:
    """Read an already-authenticated GitHub CLI token; never print it."""
    result = subprocess.run(
        ["gh", "auth", "token"], cwd=ROOT, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, check=False,
    )
    token = result.stdout.strip()
    if result.returncode or not token:
        raise RuntimeError("GitHub CLI is not authenticated. Run: gh auth login")
    return token


class GitHub:
    def __init__(self, token: str):
        self.token = token

    def request(self, method: str, path: str, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            "https://api.github.com/repos/" + REPOSITORY + path,
            data=data, method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": "Bearer " + self.token,
                "X-GitHub-Api-Version": "2022-11-28",
                "Content-Type": "application/json",
                "User-Agent": "SINTU-Termux-Relay",
            },
        )
        # GitHub queue reads are safe to retry after transient Android DNS or
        # transport failures. Mutating requests are never retried because a lost
        # response could otherwise duplicate an issue comment or other action.
        max_attempts = 3 if method == "GET" else 1
        for attempt in range(max_attempts):
            try:
                with urllib.request.urlopen(request, timeout=25) as response:
                    raw = response.read(1_000_000)
                    return json.loads(raw.decode("utf-8")) if raw else None
            except urllib.error.HTTPError as exc:
                detail = exc.read(2000).decode("utf-8", "replace")
                if method == "POST" and exc.code == 422 and "already_exists" in detail:
                    return None
                raise RuntimeError(f"GitHub API HTTP {exc.code}: {detail}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                if attempt + 1 >= max_attempts:
                    raise RuntimeError(
                        f"GitHub API transport error after {max_attempts} attempt(s): {exc}"
                    ) from None
                time.sleep(0.5 * (2 ** attempt))

    def ensure_labels(self):
        for name, color, description in (
            (QUEUED_LABEL, "1f6feb", "Allowlisted SINTU jobs waiting for Termux"),
            (RUNNING_LABEL, "fbca04", "SINTU job claimed by Termux"),
            (DONE_LABEL, "2da44e", "SINTU job completed successfully"),
            (FAILED_LABEL, "d1242f", "SINTU job failed"),
        ):
            try:
                self.request("POST", "/labels", {
                    "name": name, "color": color, "description": description
                })
            except RuntimeError as exc:
                if "already_exists" not in str(exc):
                    raise

    def pending(self):
        # Recover a job whose Android process died after claiming it. The
        # longest allowed command is 30 minutes; a 40-minute lease is safe.
        running_query = urllib.parse.urlencode({
            "state": "open", "labels": RUNNING_LABEL, "per_page": "50"
        })
        running = self.request("GET", "/issues?" + running_query) or []
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=40)
        for issue in running:
            if (
                "pull_request" in issue
                or issue.get("user", {}).get("login", "").lower() != ALLOWED_ACTOR
                or not issue.get("title", "").startswith("SINTU-CMD:")
            ):
                continue
            try:
                updated = datetime.fromisoformat(issue["updated_at"].replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            if updated < cutoff:
                self.update_issue(int(issue["number"]), labels=[QUEUED_LABEL])
                self.comment(int(issue["number"]), "♻️ Recovered stale claim after the previous Termux worker stopped responding.")
        query = urllib.parse.urlencode({
            "state": "open", "labels": QUEUED_LABEL, "per_page": "50",
            "sort": "created", "direction": "asc",
        })
        issues = self.request("GET", "/issues?" + query) or []
        eligible = [
            issue for issue in issues
            if "pull_request" not in issue
            and issue.get("user", {}).get("login", "").lower() == ALLOWED_ACTOR
            and issue.get("title", "").startswith("SINTU-CMD:")
        ]
        # GitHub's default issue order is newest-first. Always enforce FIFO
        # locally as well, so a later diagnostic cannot run before an earlier
        # git_pull_ff_only deployment command.
        return sorted(eligible, key=lambda issue: issue.get("created_at", ""))

    def comment(self, number: int, body: str):
        return self.request("POST", f"/issues/{number}/comments", {"body": body})

    def update_issue(self, number: int, **fields):
        return self.request("PATCH", f"/issues/{number}", fields)


def ensure_clean_checkout_for_fast_forward() -> None:
    """Allow only the four known runtime data files; reject every other local change.

    Untracked runtime databases/flow snapshots are owner data and must survive
    updates. Git's fast-forward merge independently refuses any untracked path
    that would be overwritten by an incoming tracked file.
    """
    result = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=30, check=False,
    )
    if result.returncode:
        raise RuntimeError("Could not verify checkout cleanliness; refusing fast-forward update.")
    protected_runtime_files = {
        "flow_auto_imported.json",
        "flow_auto_pending.json",
        "production_runtime.sqlite3",
        "sintu_termux_bridge.sqlite3",
    }
    unexpected = []
    for line in result.stdout.splitlines():
        if line.startswith("?? ") and line[3:] in protected_runtime_files:
            continue
        unexpected.append(line)
    if unexpected:
        raise RuntimeError(
            "Primary checkout has unexpected local changes; refusing git pull to protect owner files: "
            + "; ".join(unexpected[:8])
        )


def command_for(action: str, payload: dict) -> list[str]:
    if action not in ACTIONS:
        raise ValueError("Action is not on the SINTU allowlist.")
    if AUTOMATION_ONLY and action in AUTOMATION_PAUSED_ACTIONS:
        raise ValueError("Media repair and production actions are paused in SINTU automation-only mode.")
    allowed_fields = (
        {"test_path"} if action == "run_tests"
        else {"topic", "visual_style"} if action == "phase2_documentary_e2e"
        else {"topic"} if action in {"offline_video_e2e", "full_self_test", "full_studio_e2e"}
        else set()
    )
    if set(payload) - allowed_fields:
        raise ValueError("Payload fields are not valid for this action.")
    if action == "git_status":
        return ["git", "status", "--short", "--branch"]
    if action == "git_pull_ff_only":
        ensure_clean_checkout_for_fast_forward()
        return ["git", "pull", "--ff-only", "origin", "main"]
    if action == "automation_self_test":
        return [PYTHON, "scripts/automation_self_test.py", "--json"]
    if action == "compile_check":
        return [PYTHON, "-m", "compileall", "-q", "app", "scripts"]
    if action == "health_audit":
        return [PYTHON, "scripts/project_health_audit.py"]
    if action == "operational_readiness":
        return [PYTHON, "scripts/operational_readiness.py", "--json"]
    if action == "live_preflight":
        return [PYTHON, "scripts/live_e2e.py"]
    if action == "phase2_documentary_e2e":
        topic = payload.get("topic", "भारत के 5 सबसे रहस्यमय प्राचीन मंदिर")
        visual_style = payload.get("visual_style", "2d")
        if not isinstance(topic, str) or not topic.strip() or len(topic.strip()) > 300:
            raise ValueError("topic must contain 1 to 300 characters.")
        if visual_style not in {"2d", "3d"}:
            raise ValueError("visual_style must be 2d or 3d.")
        return [PYTHON, "scripts/phase2_documentary_e2e.py", "--topic", topic.strip(), "--visual-style", visual_style]
    if action == "engine_probe":
        return [PYTHON, "scripts/engine_probe.py"]
    if action == "safe_optional_install":
        return ["bash", "scripts/termux_safe_optional_install.sh"]
    if action == "restart_services":
        return ["bash", "scripts/start_services.sh"]
    if action == "media_repair":
        return [PYTHON, "scripts/repair_media.py", "--apply", "--json"]
    if action == "media_forensics":
        return [PYTHON, "scripts/media_forensics.py", "--json"]
    if action == "media_forensics_legacy":
        legacy_data_dir = Path.home() / "SINTU-AI-YOUTUBE-STUDIO"
        return [PYTHON, "scripts/media_forensics.py", "--json", "--data-dir", str(legacy_data_dir)]
    if action == "watchdog_recovery_test":
        return [PYTHON, "scripts/watchdog_recovery_test.py", "--json"]
    if action in {"offline_video_e2e", "full_self_test", "full_studio_e2e"}:
        topic = payload.get("topic")
        if topic is not None and (
            not isinstance(topic, str) or not topic.strip() or len(topic.strip()) > 300
        ):
            raise ValueError("topic must contain 1 to 300 characters.")
        if action == "offline_video_e2e":
            topic = topic or "भारत के प्राचीन किले में सुबह का सिनेमाई दृश्य"
            return [PYTHON, "scripts/live_e2e.py", "--offline-video", "--topic", topic.strip()]
        if action == "full_studio_e2e":
            topic = topic or "भारत के प्राचीन किले में सुबह का सिनेमाई दृश्य"
            return [PYTHON, "scripts/live_e2e.py", "--full-studio-e2e", "--topic", topic.strip()]
        command = [PYTHON, "scripts/sintu_self_test.py"]
        if topic:
            command += ["--topic", topic.strip()]
        return command
    if action == "main_worktree_tests":
        return [PYTHON, "scripts/termux_main_worktree_tests.py"]
    if action == "run_tests":
        test_path = payload.get("test_path")
        if test_path:
            candidate = Path(test_path)
            if (
                candidate.is_absolute() or ".." in candidate.parts
                or len(candidate.parts) != 2 or candidate.parts[0] != "tests"
                or candidate.suffix != ".py" or not (ROOT / candidate).is_file()
            ):
                raise ValueError("test_path must name an existing Python file directly inside tests/.")
            return [PYTHON, "-m", "pytest", test_path, "-q"]
        return [PYTHON, "-m", "pytest", "-q"]
    raise ValueError("Action is not on the SINTU allowlist.")


def parse_issue_payload(raw_body: str | None) -> dict:
    """Read the machine-readable first line; allow human instructions below it.

    Queue issues intentionally contain a one-line JSON command followed by
    explanatory prose. Parsing the entire Markdown body rejects that format
    with JSONDecodeError: Extra data.
    """
    body = (raw_body or "").strip()
    if not body:
        return {}
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        first_line = body.splitlines()[0].strip()
        payload = json.loads(first_line)
    if not isinstance(payload, dict):
        raise ValueError("Issue command must be a JSON object on the first line.")
    return payload


def process_issue(github: GitHub, issue: dict) -> bool:
    number = int(issue["number"])
    action = None
    # Claim first by changing the queue label. A single worker is expected per device.
    github.update_issue(number, labels=[RUNNING_LABEL])
    github.comment(number, "🤖 SINTU Termux worker claimed this job. Execution started.")
    try:
        body = parse_issue_payload(issue.get("body"))
        if not isinstance(body, dict) or set(body) - {"action", "topic", "test_path", "visual_style"}:
            raise ValueError("Issue body must be JSON with only action, topic, test_path, and visual_style fields.")
        action = body.get("action")
        if not isinstance(action, str):
            raise ValueError("Missing string action.")
        payload = {key: body[key] for key in ("topic", "test_path", "visual_style") if key in body}
        command = command_for(action, payload)
        completed = subprocess.run(
            command, cwd=ROOT, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=1800, check=False,
            env={**os.environ, "PYTHONUNBUFFERED": "1",
                 **({"SINTU_QUEUE_EXECUTOR": "github_termux_relay"} if action == "restart_services" else {})},
        )
        success = completed.returncode == 0
        output = (completed.stdout or "")[-MAX_ISSUE_OUTPUT_CHARS:] or "(no command output)"
        status = "SUCCESS" if success else f"FAILED (exit {completed.returncode})"
        label = DONE_LABEL if success else FAILED_LABEL
    except subprocess.TimeoutExpired:
        success, output, status, label = False, "Execution exceeded the 30-minute safety timeout.", "FAILED (timeout)", FAILED_LABEL
    except Exception as exc:
        success, output, status, label = False, str(exc), "FAILED (validation/runtime error)", FAILED_LABEL

    restart_requested = success and action == "restart_services"
    try:
        github.comment(
            number,
            f"## SINTU Termux result: {status}\n\n"
            f"Device: Android Termux\n\n"
            f"\x60\x60\x60text\n{output}\n\x60\x60\x60",
        )
        github.update_issue(number, state="closed", labels=[label])
    except Exception:
        if restart_requested:
            # The delayed restart is already scheduled. Exit even if GitHub
            # acknowledgement is temporarily unavailable; stale-claim
            # recovery can safely requeue the issue after the lease expires.
            return True
        raise
    return restart_requested


def process_pending(github: GitHub, issues: list[dict]) -> bool:
    """Drain ordinary work before a restart, then let the relay exit cleanly."""
    restart_issue = None
    for issue in issues:
        try:
            body = parse_issue_payload(issue.get("body"))
        except (TypeError, ValueError):
            body = {}
        if isinstance(body, dict) and body.get("action") == "restart_services":
            if restart_issue is None:
                restart_issue = issue
            continue
        process_issue(github, issue)
    if restart_issue is not None:
        return process_issue(github, restart_issue)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=float, default=15.0)
    parser.add_argument("--lock-file", default=str(Path.home() / ".sintu" / "github-relay.lock"))
    args = parser.parse_args()
    if not 5 <= args.interval <= 300:
        print("--interval must be between 5 and 300 seconds.", file=sys.stderr)
        return 2
    lock_path = Path(args.lock_file).expanduser()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_handle = lock_path.open("w")
    try:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Another SINTU GitHub relay already holds the process lock.", file=sys.stderr)
        return 0
    try:
        github = GitHub(github_token())
        github.ensure_labels()
    except Exception as exc:
        print(f"SINTU GitHub relay unavailable: {exc}", file=sys.stderr)
        return 2
    print(f"SINTU GitHub relay watching {REPOSITORY} as {ALLOWED_ACTOR}", flush=True)
    while True:
        try:
            issues = github.pending()
            # A heartbeat means authentication and at least one complete GitHub
            # queue poll succeeded; the singleton lock alone cannot prove that.
            write_relay_heartbeat()
            if not issues and args.once:
                return 0
            if process_pending(github, issues):
                # start_services.sh has scheduled a delayed worker restart.
                # Exit now so this process cannot claim another issue during
                # the restart grace period and be killed mid-command.
                return 0
            if args.once:
                return 0
            time.sleep(args.interval if not issues else 1)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:
            print(f"GitHub relay error: {exc}", file=sys.stderr, flush=True)
            if args.once:
                return 1
            time.sleep(max(args.interval, 15))


if __name__ == "__main__":
    raise SystemExit(main())
