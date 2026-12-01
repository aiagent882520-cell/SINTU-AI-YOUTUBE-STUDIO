from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

from scripts.github_termux_relay import write_relay_heartbeat

SELF_TEST_PATH = Path(__file__).resolve().parents[1] / "scripts" / "automation_self_test.py"
SPEC = importlib.util.spec_from_file_location("sintu_automation_self_test", SELF_TEST_PATH)
automation_self_test = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(automation_self_test)


def test_relay_heartbeat_is_atomically_written_without_credentials(tmp_path):
    target = tmp_path / ".sintu" / "github-relay.heartbeat"

    write_relay_heartbeat(target)

    assert target.is_file()
    assert target.read_text(encoding="utf-8").endswith("+00:00")
    assert list(target.parent.iterdir()) == [target]


def test_automation_self_test_rejects_missing_relay_heartbeat(tmp_path):
    with pytest.raises(RuntimeError, match="has not recorded"):
        automation_self_test.relay_heartbeat_status(tmp_path / "missing")


def test_automation_self_test_rejects_stale_relay_heartbeat(tmp_path):
    target = tmp_path / "github-relay.heartbeat"
    target.write_text("old poll", encoding="utf-8")
    os.utime(target, (100.0, 100.0))

    with pytest.raises(RuntimeError, match="stale"):
        automation_self_test.relay_heartbeat_status(target, now=2201.0)


def test_automation_self_test_accepts_recent_relay_heartbeat(tmp_path):
    target = tmp_path / "github-relay.heartbeat"
    target.write_text("successful poll", encoding="utf-8")
    os.utime(target, (2195.0, 2195.0))

    assert automation_self_test.relay_heartbeat_status(target, now=2200.0) == {
        "last_successful_poll_age_seconds": 5.0
    }



def test_termux_boot_status_rejects_missing_entrypoint(tmp_path):
    source = tmp_path / "termux_boot.sh"
    source.write_text("#!/bin/sh\\necho boot\\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="not installed"):
        automation_self_test.termux_boot_status(tmp_path / "boot" / "10-sintu.sh", source)


def test_termux_boot_status_rejects_outdated_entrypoint(tmp_path):
    source = tmp_path / "termux_boot.sh"
    source.write_text("#!/bin/sh\\necho current\\n", encoding="utf-8")
    installed = tmp_path / "boot" / "10-sintu.sh"
    installed.parent.mkdir()
    installed.write_text("#!/bin/sh\\necho old\\n", encoding="utf-8")
    installed.chmod(0o700)

    with pytest.raises(RuntimeError, match="outdated"):
        automation_self_test.termux_boot_status(installed, source)


def test_termux_boot_status_accepts_current_executable_entrypoint(tmp_path):
    source = tmp_path / "termux_boot.sh"
    source.write_text("#!/bin/sh\\necho current\\n", encoding="utf-8")
    installed = tmp_path / "boot" / "10-sintu.sh"
    installed.parent.mkdir()
    installed.write_bytes(source.read_bytes())
    installed.chmod(0o700)

    result = automation_self_test.termux_boot_status(installed, source)

    assert result == {
        "installed": str(installed),
        "executable": True,
        "matches_repository": True,
    }



def test_termux_boot_status_rejects_symlink_entrypoint(tmp_path):
    source = tmp_path / "termux_boot.sh"
    source.write_text("#!/bin/sh\\necho current\\n", encoding="utf-8")
    installed = tmp_path / "boot" / "10-sintu.sh"
    installed.parent.mkdir()
    installed.symlink_to(source)

    with pytest.raises(RuntimeError, match="unsafe"):
        automation_self_test.termux_boot_status(installed, source)
