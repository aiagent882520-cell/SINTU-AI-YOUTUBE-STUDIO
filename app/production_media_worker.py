"""Durable background executor for Owner-approved production media jobs."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Callable

from . import durable_render_queue

logger = logging.getLogger(__name__)
MEDIA_PROJECT_PREFIX = "production-media:"


class ProductionMediaWorker:
    def __init__(self, *, poll_interval: float = 2.0, lease_seconds: int = 1800) -> None:
        self.poll_interval = max(0.25, float(poll_interval))
        self.lease_seconds = max(60, min(int(lease_seconds), 86400))
        self._executor: Callable[..., dict] | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._last_poll_at: str | None = None
        self._last_error: str | None = None
        self._completed = 0
        self._failed = 0

    def configure(self, executor: Callable[..., dict]) -> None:
        self._executor = executor

    @property
    def is_running(self) -> bool:
        with self._lock:
            return bool(self._thread and self._thread.is_alive())

    def status(self) -> dict:
        with self._lock:
            return {
                "running": bool(self._thread and self._thread.is_alive()),
                "queue": "SQLite durable render queue",
                "job_namespace": MEDIA_PROJECT_PREFIX,
                "lease_seconds": self.lease_seconds,
                "last_poll_at": self._last_poll_at,
                "last_error": self._last_error,
                "completed": self._completed,
                "failed_or_retried": self._failed,
            }

    def start(self) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            if self._executor is None:
                raise RuntimeError("Production media worker executor is not configured.")
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="sintu-production-media-worker", daemon=True
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        with self._lock:
            thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(max(0.0, float(timeout)))
        with self._lock:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._thread = None

    def _execute_claimed(self, item: dict) -> None:
        item_id, token = item["id"], item["lease_token"]
        payload = item.get("payload") or {}
        owner = item.get("owner") or ""
        run_id = str(payload.get("run_id") or "")
        if not owner or len(run_id) != 32:
            durable_render_queue.fail(item_id, token, "Malformed production media job payload.", retry_base_seconds=30)
            return
        heartbeat_stop = threading.Event()
        heartbeat_lost = threading.Event()

        def heartbeat_loop() -> None:
            interval = max(2.0, min(10.0, self.lease_seconds / 3))
            while not heartbeat_stop.wait(interval):
                try:
                    if durable_render_queue.cancellation_requested(item_id, token):
                        try:
                            from .render_process import cancel_render_process
                            cancel_render_process(item_id)
                        except Exception:
                            logger.exception("Could not interrupt active FFmpeg process for cancelled media job.")
                    if not durable_render_queue.heartbeat(item_id, token, lease_seconds=self.lease_seconds):
                        heartbeat_lost.set()
                        return
                except Exception:
                    logger.exception("Production media queue heartbeat failed.")
                    heartbeat_lost.set()
                    return

        heartbeat_thread = threading.Thread(
            target=heartbeat_loop, name="sintu-production-media-heartbeat", daemon=True
        )
        heartbeat_thread.start()
        try:
            if durable_render_queue.cancellation_requested(item_id, token):
                durable_render_queue.finalize_cancelled(item_id, token)
                return
            def report_progress(update: dict) -> None:
                if durable_render_queue.cancellation_requested(item_id, token):
                    raise RuntimeError("Production media cancellation requested by Owner.")
                if not durable_render_queue.update_progress(item_id, token, update):
                    heartbeat_lost.set()
                    raise RuntimeError("Production media job lost its lease while saving progress.")

            result = self._executor(
                run_id, owner, payload.get("media_input") or {},
                item.get("progress") or {}, report_progress, item_id,
            )
            if heartbeat_lost.is_set():
                logger.error("Discarding production media result after queue lease ownership was lost.")
                return
            if durable_render_queue.cancellation_requested(item_id, token):
                durable_render_queue.finalize_cancelled(item_id, token)
                return
            if not durable_render_queue.complete(item_id, token, result if isinstance(result, dict) else {"result": result}):
                logger.error("Production media result could not be committed because its lease was lost or cancelled.")
                return
            with self._lock:
                self._completed += 1
        except Exception as exc:
            logger.exception("Durable production media job failed.")
            status = durable_render_queue.fail(item_id, token, str(exc), retry_base_seconds=60)
            with self._lock:
                self._failed += 1
            if status == "queued":
                logger.warning("Production media job %s returned to retry queue.", item_id)
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=2.0)

    def _loop(self) -> None:
        durable_render_queue.ensure_schema()
        while not self._stop.is_set():
            error = None
            try:
                durable_render_queue.recover_expired_leases()
                item = durable_render_queue.claim_next(
                    "sintu-production-media-worker",
                    lease_seconds=self.lease_seconds,
                    project_id_prefix=MEDIA_PROJECT_PREFIX,
                )
                if item:
                    self._execute_claimed(item)
            except Exception as exc:
                logger.exception("Production media worker queue poll failed.")
                error = str(exc)[:500]
            with self._lock:
                self._last_poll_at = datetime.now(timezone.utc).isoformat()
                self._last_error = error
            self._stop.wait(self.poll_interval)


production_media_worker = ProductionMediaWorker()
