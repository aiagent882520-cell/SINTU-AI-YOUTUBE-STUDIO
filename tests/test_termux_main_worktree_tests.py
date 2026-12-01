"""Safety regression tests for the isolated Termux main worktree runner."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from scripts import termux_main_worktree_tests as runner


def _configure(tmp_path, monkeypatch, *, registered=(), dirty=()):
    root = tmp_path / "checkout"
    root.mkdir()
    base = tmp_path / ".sintu" / "worktrees" / "main-verified"
    monkeypatch.setattr(runner, "ROOT", root)
    monkeypatch.setattr(runner, "BASE", base)
    monkeypatch.setattr(runner.Path, "home", classmethod(lambda cls: tmp_path))
    registered_paths = {Path.resolve() for Path in registered}
    dirty_paths = {Path.resolve() for Path in dirty}
    calls = []

    def fake_git(*args, cwd=root):
        calls.append(args)
        if args == ("worktree", "list", "--porcelain"):
            return "".join(f"worktree {p}\n" for p in registered_paths)
        if args[:3] == ("-C", str(args[1]) if len(args) > 1 else "", "status"):
            path = __import__("pathlib").Path(args[1]).resolve()
            return " M owner-data.txt" if path in dirty_paths else ""
        if args[:3] == ("-C", str(args[1]) if len(args) > 1 else "", "rev-parse"):
            return "main-sha"
        if args == ("rev-parse", "origin/main"):
            return "main-sha"
        return ""

    monkeypatch.setattr(runner, "git", fake_git)
    return base, calls


def test_dirty_registered_path_is_preserved_and_numbered_fallback_selected(tmp_path, monkeypatch):
    base, calls = _configure(tmp_path, monkeypatch)
    base.mkdir(parents=True)
    dirty = {base.resolve()}

    def fake_git(*args, cwd=runner.ROOT):
        calls.append(args)
        if args == ("worktree", "list", "--porcelain"):
            return f"worktree {base.resolve()}\n"
        if args[:1] == ("-C",) and "status" in args:
            return " M owner-data.txt" if __import__("pathlib").Path(args[1]).resolve() in dirty else ""
        return ""

    monkeypatch.setattr(runner, "git", fake_git)
    selected = runner.choose_safe_worktree()
    assert selected == base.with_name(base.name + "-1")
    assert base.is_dir()


def test_existing_unregistered_directory_is_skipped(tmp_path, monkeypatch):
    base, _ = _configure(tmp_path, monkeypatch)
    base.mkdir(parents=True)
    selected = runner.choose_safe_worktree()
    assert selected == base.with_name(base.name + "-1")


def test_symlinked_parent_is_refused_before_git_access(tmp_path, monkeypatch):
    base, calls = _configure(tmp_path, monkeypatch)
    base.parent.parent.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    base.parent.symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError, match="symlink"):
        runner.choose_safe_worktree()
    assert calls == []


def test_new_worktree_is_created_and_head_verified(tmp_path, monkeypatch):
    base, calls = _configure(tmp_path, monkeypatch)
    worktree = base
    registered = set()

    def fake_git(*args, cwd=runner.ROOT):
        calls.append(args)
        if args == ("fetch", "origin", "main:refs/remotes/origin/main"):
            return ""
        if args == ("worktree", "list", "--porcelain"):
            return "".join(f"worktree {p}\n" for p in registered)
        if args[:2] == ("worktree", "add"):
            worktree.mkdir(parents=True, exist_ok=True)
            registered.add(worktree.resolve())
            return ""
        if args[:1] == ("-C",) and args[2:] == ("rev-parse", "HEAD"):
            return "main-sha"
        if args == ("rev-parse", "origin/main"):
            return "main-sha"
        return ""

    monkeypatch.setattr(runner, "git", fake_git)
    assert runner.prepare_worktree(worktree) == "main-sha"
    assert worktree.is_dir()
    assert ("worktree", "add", "--detach", str(worktree), "origin/main") in calls


def test_dirty_registered_worktree_is_never_checked_out(tmp_path, monkeypatch):
    base, calls = _configure(tmp_path, monkeypatch)
    base.mkdir(parents=True)
    registered = {base.resolve()}

    def fake_git(*args, cwd=runner.ROOT):
        calls.append(args)
        if args == ("fetch", "origin", "main:refs/remotes/origin/main"):
            return ""
        if args == ("worktree", "list", "--porcelain"):
            return f"worktree {base.resolve()}\n"
        if args[:1] == ("-C",) and args[2:4] == ("status", "--porcelain"):
            return " M owner-data.txt"
        return ""

    monkeypatch.setattr(runner, "git", fake_git)
    with pytest.raises(RuntimeError, match="became dirty"):
        runner.prepare_worktree(base)
    assert not any(args[:1] == ("-C",) and "checkout" in args for args in calls)


def test_worktree_head_must_match_origin_main(tmp_path, monkeypatch):
    base, _ = _configure(tmp_path, monkeypatch)

    def fake_git(*args, cwd=runner.ROOT):
        if args == ("fetch", "origin", "main:refs/remotes/origin/main"):
            return ""
        if args == ("worktree", "list", "--porcelain"):
            return ""
        if args[:2] == ("worktree", "add"):
            base.mkdir(parents=True, exist_ok=True)
            return ""
        if args[:1] == ("-C",) and args[2:] == ("rev-parse", "HEAD"):
            return "old-sha"
        if args == ("rev-parse", "origin/main"):
            return "new-sha"
        return ""

    monkeypatch.setattr(runner, "git", fake_git)
    with pytest.raises(RuntimeError, match="does not match"):
        runner.prepare_worktree(base)


def test_main_runs_pytest_in_selected_isolated_worktree(tmp_path, monkeypatch, capsys):
    base, _ = _configure(tmp_path, monkeypatch)
    monkeypatch.setattr(runner, "choose_safe_worktree", lambda: base)
    monkeypatch.setattr(runner, "prepare_worktree", lambda path: "verified-main-sha")
    monkeypatch.setattr(runner, "PYTHON", tmp_path / "python")
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured.update(kwargs)
        return SimpleNamespace(returncode=0, stdout="12 passed\n")

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    assert runner.main() == 0
    assert captured["command"] == [str(tmp_path / "python"), "-m", "pytest", "-q"]
    assert captured["cwd"] == base
    assert captured["timeout"] == 1800
    assert captured["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
    output = capsys.readouterr().out
    assert "SINTU_MAIN_WORKTREE=verified-main-sha" in output
    assert "SINTU_MAIN_WORKTREE_TEST_EXIT=0" in output
