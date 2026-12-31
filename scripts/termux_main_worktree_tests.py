#!/usr/bin/env python3
"""Run latest-main tests in an isolated Termux worktree without touching dirty paths."""
from __future__ import annotations
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = Path.home() / ".sintu" / "worktrees" / "main-verified"
PYTHON = ROOT / ".venv" / "bin" / "python"
if not PYTHON.is_file():
    PYTHON = Path(sys.executable)


def git(*args: str, cwd: Path = ROOT) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=180)
    if result.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed ({result.returncode}):\n{result.stdout[-5000:]}")
    return result.stdout.strip()


def registered_worktrees() -> set[Path]:
    return {Path(line[9:]).resolve() for line in git("worktree", "list", "--porcelain").splitlines()
            if line.startswith("worktree ")}


def choose_safe_worktree() -> Path:
    home = Path.home().resolve()
    parent = BASE.parent
    for path in (parent.parent, parent):
        if path.is_symlink():
            raise RuntimeError(f"Verification parent is a symlink: {path}")
    parent.mkdir(parents=True, exist_ok=True)
    registered = registered_worktrees()
    for index in range(1000):
        candidate = BASE if index == 0 else BASE.with_name(f"{BASE.name}-{index}")
        if candidate.is_symlink():
            continue
        resolved = candidate.resolve()
        if not resolved.is_relative_to(home):
            continue
        if not candidate.exists():
            return candidate
        if resolved not in registered:
            continue
        dirty = git("-C", str(candidate), "status", "--porcelain", "--untracked-files=all")
        if not dirty:
            return candidate
        # Preserve dirty registered worktree and try a fresh numbered path.
    raise RuntimeError("No safe verification path available; all existing paths were preserved.")


def prepare_worktree(worktree: Path) -> str:
    git("fetch", "origin", "main:refs/remotes/origin/main")
    registered = registered_worktrees()
    resolved = worktree.resolve()
    if worktree.exists():
        if resolved not in registered:
            raise RuntimeError("Selected path is not a registered Git worktree; refusing to modify it.")
        if git("-C", str(worktree), "status", "--porcelain", "--untracked-files=all"):
            raise RuntimeError("Selected verification worktree became dirty; refusing to modify it.")
        git("-C", str(worktree), "checkout", "--detach", "origin/main")
    else:
        if resolved in registered:
            raise RuntimeError("Git reports selected worktree registered but directory is missing.")
        git("worktree", "add", "--detach", str(worktree), "origin/main")
    head = git("-C", str(worktree), "rev-parse", "HEAD")
    if head != git("rev-parse", "origin/main"):
        raise RuntimeError("Isolated worktree HEAD does not match fetched origin/main.")
    return head


def main() -> int:
    try:
        worktree = choose_safe_worktree()
        head = prepare_worktree(worktree)
        print(f"SINTU_MAIN_WORKTREE={head}", flush=True)
        print(f"SINTU_MAIN_WORKTREE_PATH={worktree}", flush=True)
        # Runtime .env overrides must not silently rewrite the unit-test defaults.
        # In particular, a device configured for Wikimedia documentary sourcing
        # must not turn offline procedural fallback tests into network-dependent
        # Commons lookups. Dedicated tests can set these variables explicitly.
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        env.pop("SINTU_DOCUMENTARY_IMAGE_SOURCE", None)
        env.pop("SINTU_IMAGE_GENERATION_MODE", None)
        # Keep offline tests independent of project .env provider settings.
        env["SINTU_DOCUMENTARY_IMAGE_SOURCE"] = "procedural"
        result = subprocess.run([str(PYTHON), "-m", "pytest", "-q"], cwd=worktree,
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=1800, check=False, env=env)
        output = result.stdout or "(pytest produced no output)"
        print(output[-16000:], end="" if output.endswith("\n") else "\n")
        print(f"SINTU_MAIN_WORKTREE_TEST_EXIT={result.returncode}")
        return result.returncode
    except subprocess.TimeoutExpired:
        print("Isolated main test suite exceeded the 30-minute timeout.", file=sys.stderr)
        return 124
    except Exception as exc:
        print(f"Isolated main test suite could not start: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
