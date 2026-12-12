"""Durable in-process supervisor for queued production runs.

Only status='queued' is eligible for automatic pickup. Paused runs are deliberately
excluded because they represent failed independent checks, missing documentary
evidence, or an explicit human-review checkpoint. Expired worker leases are
recovered by the supervisor even when no client is polling the run API.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Callable

from .production_runtime import execute_run, list_queued_runs, recover_stale_runs

logger = logging.getLogger(__name__)


class ProductionRunSupervisor:
    def __init__(
        self,
        *,
        poll_interval: float = 5.0,
        batch_size: int = 5,
        queued_reader: Callable[..., list[dict[str, str]]] = list_queued_runs,
        run_executor: Callable[[str, str], None] = execute_run,
        stale_recoverer: Callable[[], int] = recover_stale_runs,
    ) -> None:
        self.poll_interval = max(0.25, float(poll_interval))
        self.batch_size = max(1, min(int(batch_size), 50))
        self._queued_reader = queued_reader
        self._run_executor = run_executor
        self._stale_recoverer = stale_recoverer
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._last_poll_at: str | None = None
        self._last_error: str | None = None
        self._last_recovered_count = 0
        self._last_queue_depth = 0
        self._runs_claimed = 0
        self._runs_failed_unexpectedly = 0

    @property
    def is_running(self) -> bool:
        """Whether the background supervisor thread is currently alive."""
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def status(self) -> dict:
        """Return secret-free worker liveness and operational counters."""
        # Read the property before acquiring the counter lock: is_running uses the
        # same lock, and the lock is intentionally not re-entrant.
        thread_alive = self.is_running
        with self._lock:
            return {
                "running": thread_alive,
                "mode": "single in-process worker with persistent SQLite queue",
                "auto_pickup_status": "queued_only",
                "paused_runs_require_owner_review": True,
                "poll_interval_seconds": self.poll_interval,
                "batch_size": self.batch_size,
                "last_poll_at": self._last_poll_at,
                "last_error": self._last_error,
                "last_recovered_expired_runs": self._last_recovered_count,
                "last_observed_queue_depth": self._last_queue_depth,
                "runs_executor_calls_completed": self._runs_claimed,
                "unexpected_executor_errors": self._runs_failed_unexpectedly,
            }

    def start(self) -> bool:
        """Start one daemon worker loop; repeated startup calls are harmless."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="sintu-production-run-supervisor",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 2.0) -> None:
        """Stop queue polling without forcibly interrupting an active model call."""
        self._stop_event.set()
        with self._lock:
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, float(timeout)))
        with self._lock:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._thread = None

    def _record_poll(
        self, *, recovered: int = 0, queue_depth: int = 0, error: str | None = None
    ) -> None:
        with self._lock:
            self._last_poll_at = datetime.now(timezone.utc).isoformat()
            self._last_recovered_count = max(0, int(recovered))
            self._last_queue_depth = max(0, int(queue_depth))
            self._last_error = error[:500] if error else None

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            recovered = 0
            queue_depth = 0
            poll_error = None
            try:
                # Atomic lease-expiry recovery runs independently of HTTP polling.
                recovered = self._stale_recoverer()
                queued = self._queued_reader(limit=self.batch_size)
                queue_depth = len(queued)
                for run in queued:
                    if self._stop_event.is_set():
                        break
                    run_id = str(run.get("id") or "")
                    owner = str(run.get("owner_username") or "")
                    if not run_id or not owner:
                        logger.error("Skipping malformed queued production run record.")
                        continue
                    try:
                        # Runtime's atomic fenced claim prevents duplicate execution when
                        # FastAPI BackgroundTasks or another process races this supervisor.
                        self._run_executor(run_id, owner)
                        with self._lock:
                            self._runs_claimed += 1
                    except Exception as exc:
                        with self._lock:
                            self._runs_failed_unexpectedly += 1
                        logger.exception("Production run supervisor caught an unexpected worker error.")
                        poll_error = str(exc)
            except Exception as exc:
                logger.exception("Production run supervisor could not inspect its queue.")
                poll_error = str(exc)
            self._record_poll(recovered=recovered, queue_depth=queue_depth, error=poll_error)
            self._stop_event.wait(self.poll_interval)


supervisor = ProductionRunSupervisor()
