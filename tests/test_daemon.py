from __future__ import annotations

from pathlib import Path

from immich_frigate_face_sync import daemon
from immich_frigate_face_sync.config import Settings
from immich_frigate_face_sync.http import RetryExhaustedError
from immich_frigate_face_sync.sync import RegistrationBlocked


class _StubClient:
    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    def check(self) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError("connection refused")


def settings(tmp_path: Path, *, readiness_timeout: int = 60) -> Settings:
    return Settings(
        immich_url="http://immich",
        immich_api_key="secret",
        frigate_url="http://frigate",
        frigate_api_key=None,
        sync_interval_seconds=86400,
        faces_per_person=1,
        people_mode="favorites",
        data_dir=tmp_path,
        log_level="INFO",
        dry_run=True,
        run_once=True,
        health_host="127.0.0.1",
        health_port=8080,
        request_timeout_seconds=10,
        max_assets_per_person=10,
        failure_retry_seconds=900,
        readiness_timeout_seconds=readiness_timeout,
    )


def test_wait_returns_when_dependencies_answer(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(daemon, "READINESS_POLL_SECONDS", 0.01)
    immich = _StubClient(0)
    frigate = _StubClient(0)

    daemon.wait_for_dependencies(settings(tmp_path), immich, frigate, lambda: False)  # type: ignore[arg-type]

    assert immich.calls == 1
    assert frigate.calls == 1


def test_wait_retries_until_dependencies_answer(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(daemon, "READINESS_POLL_SECONDS", 0.01)
    immich = _StubClient(2)
    frigate = _StubClient(1)

    daemon.wait_for_dependencies(settings(tmp_path), immich, frigate, lambda: False)  # type: ignore[arg-type]

    assert immich.calls == 3
    assert frigate.calls == 3


def test_wait_gives_up_after_the_timeout(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(daemon, "READINESS_POLL_SECONDS", 0.01)
    immich = _StubClient(100)
    frigate = _StubClient(100)

    daemon.wait_for_dependencies(
        settings(tmp_path, readiness_timeout=0), immich, frigate, lambda: False  # type: ignore[arg-type]
    )

    assert immich.calls == 1


def test_wait_stops_when_shutdown_is_requested(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(daemon, "READINESS_POLL_SECONDS", 0.01)
    immich = _StubClient(100)
    frigate = _StubClient(100)

    daemon.wait_for_dependencies(settings(tmp_path), immich, frigate, lambda: True)  # type: ignore[arg-type]

    assert immich.calls == 1


def test_failure_status_follows_the_cause_chain() -> None:
    cause = RetryExhaustedError("Frigate register", 2, TimeoutError("timed out"))
    blocked = RegistrationBlocked("Frigate stopped answering face registrations")
    blocked.__cause__ = cause
    assert daemon._failure_status(blocked) == ("ok", "error")

    immich_cause = RetryExhaustedError("Immich people", 3, TimeoutError("timed out"))
    assert daemon._failure_status(immich_cause) == ("error", "ok")
    assert daemon._failure_status(RuntimeError("boom")) == ("error", "error")
