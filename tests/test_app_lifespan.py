from __future__ import annotations

import asyncio

import pytest

from app import main


def test_app_lifespan_recovers_starts_and_stops_workers(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "recover_interrupted_runs", lambda: calls.append("recover"))
    monkeypatch.setattr(main.durable_render_queue, "recover_expired_leases",
                        lambda: calls.append("leases"))
    monkeypatch.setattr(main.production_factory_supervisor, "start",
                        lambda: calls.append("supervisor.start"))
    monkeypatch.setattr(main.production_factory_supervisor, "stop",
                        lambda: calls.append("supervisor.stop"))
    monkeypatch.setattr(main, "start_flow_auto_import",
                        lambda data_dir, video_dir: calls.append(("flow.start", data_dir, video_dir)))
    monkeypatch.setattr(main, "stop_flow_auto_import",
                        lambda: calls.append("flow.stop"))

    async def exercise_lifespan():
        async with main.app.router.lifespan_context(main.app):
            assert calls[:4] == [
                "recover",
                "leases",
                "supervisor.start",
                ("flow.start", main.DATA_DIR, main.AI_VIDEO_DIR),
            ]
            assert "supervisor.stop" not in calls

    asyncio.run(exercise_lifespan())
    assert calls[-2:] == ["supervisor.stop", "flow.stop"]


def test_app_lifespan_cleans_up_if_startup_fails(monkeypatch):
    calls = []

    def fail_recovery():
        calls.append("recover")
        raise RuntimeError("recovery failed")

    monkeypatch.setattr(main, "recover_interrupted_runs", fail_recovery)
    monkeypatch.setattr(main.production_factory_supervisor, "stop",
                        lambda: calls.append("supervisor.stop"))
    monkeypatch.setattr(main, "stop_flow_auto_import",
                        lambda: calls.append("flow.stop"))

    async def exercise_failing_startup():
        with pytest.raises(RuntimeError, match="recovery failed"):
            async with main.app.router.lifespan_context(main.app):
                pass

    asyncio.run(exercise_failing_startup())
    assert calls == ["recover", "supervisor.stop", "flow.stop"]
