from __future__ import annotations

import logging
import signal
import time
from collections.abc import Callable

from .config import Settings
from .frigate import FrigateClient
from .health import HealthState, start_health_server
from .http import RetryExhaustedError
from .immich import ImmichClient
from .state import StateStore
from .sync import SyncEngine

LOGGER = logging.getLogger(__name__)

READINESS_POLL_SECONDS = 5.0


def wait_for_dependencies(
    settings: Settings,
    immich: ImmichClient,
    frigate: FrigateClient,
    is_stopping: Callable[[], bool],
) -> None:
    """Wait for Immich and Frigate to answer before the first cycle.

    A stack restart can bring this container up before its dependencies are
    listening. Without this wait the first cycle fails and the daemon then
    sleeps for a full sync interval before trying again.
    """
    deadline = time.monotonic() + settings.readiness_timeout_seconds
    waiting = False
    while True:
        problems: list[str] = []
        try:
            immich.check()
        except Exception as exc:  # noqa: BLE001
            problems.append(f"immich: {exc}")
        try:
            frigate.check()
        except Exception as exc:  # noqa: BLE001
            problems.append(f"frigate: {exc}")
        if not problems:
            if waiting:
                LOGGER.info("Dependencies are ready")
            return
        if is_stopping():
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            LOGGER.warning(
                "Dependencies still unavailable after %ss (%s); starting the sync cycle anyway",
                settings.readiness_timeout_seconds,
                "; ".join(problems),
            )
            return
        if not waiting:
            LOGGER.info("Waiting for dependencies: %s", "; ".join(problems))
            waiting = True
        time.sleep(min(READINESS_POLL_SECONDS, remaining))


def _failure_status(exc: Exception) -> tuple[str, str]:
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, RetryExhaustedError):
            if cause.label.startswith("Frigate"):
                return "ok", "error"
            if cause.label.startswith("Immich"):
                return "error", "ok"
        cause = cause.__cause__
    return "error", "error"


def run(settings: Settings) -> int:
    stop = False

    def _stop(_signum: int, _frame: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    health = HealthState(config_valid=True)
    server = start_health_server(health, settings.health_host, settings.health_port)
    state = StateStore(settings.db_path)
    immich = ImmichClient(
        settings.immich_url, settings.immich_api_key, settings.request_timeout_seconds
    )
    frigate = FrigateClient(
        settings.frigate_url, settings.frigate_api_key, settings.request_timeout_seconds
    )
    engine = SyncEngine(settings, immich, frigate, state)
    try:
        wait_for_dependencies(settings, immich, frigate, lambda: stop)
        while not stop:
            delay = settings.sync_interval_seconds
            try:
                stats = engine.sync_once()
                if stats["errors"]:
                    health.mark_sync(False, "ok", "error", f"sync errors={stats['errors']}")
                elif stats["degraded"]:
                    reasons = []
                    if not stats["frigate_available"]:
                        reasons.append("Frigate face list unavailable")
                    if stats["skipped_faces"]:
                        reasons.append(f"{stats['skipped_faces']} face(s) skipped")
                    health.mark_sync(False, "ok", "error", "degraded: " + ", ".join(reasons))
                else:
                    health.mark_sync(True, "ok", "ok")
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("Sync cycle failed: %s", exc)
                immich_status, frigate_status = _failure_status(exc)
                health.mark_sync(False, immich_status, frigate_status, str(exc))
                if settings.run_once:
                    return 1
                delay = settings.failure_retry_seconds
            if settings.run_once:
                return 0
            LOGGER.info("Next sync in %ss", delay)
            deadline = time.monotonic() + delay
            while not stop and time.monotonic() < deadline:
                time.sleep(min(1.0, deadline - time.monotonic()))
        return 0
    finally:
        server.shutdown()
        immich.close()
        frigate.close()
        state.close()
