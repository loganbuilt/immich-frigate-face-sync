from __future__ import annotations

import httpx
import pytest

from immich_frigate_face_sync.http import RetryExhaustedError, with_retries


def test_retry_error_names_the_operation_and_exception_type() -> None:
    def operation() -> None:
        raise httpx.ReadTimeout("timed out")

    with pytest.raises(RetryExhaustedError) as excinfo:
        with_retries(operation, "Frigate GET /faces", attempts=2)

    error = excinfo.value
    assert error.label == "Frigate GET /faces"
    assert error.attempts == 2
    assert "Frigate GET /faces" in str(error)
    assert "ReadTimeout" in str(error)


def test_connect_and_read_timeouts_are_distinguishable() -> None:
    def read_timeout() -> None:
        raise httpx.ReadTimeout("timed out")

    def connect_timeout() -> None:
        raise httpx.ConnectTimeout("timed out")

    with pytest.raises(RetryExhaustedError) as read_error:
        with_retries(read_timeout, "Frigate GET /faces", attempts=1)
    with pytest.raises(RetryExhaustedError) as connect_error:
        with_retries(connect_timeout, "Frigate GET /faces", attempts=1)

    assert "ReadTimeout" in str(read_error.value)
    assert "ConnectTimeout" in str(connect_error.value)


def test_non_retryable_status_is_raised_immediately() -> None:
    request = httpx.Request("GET", "http://immich/api/people")
    response = httpx.Response(404, request=request)

    def operation() -> None:
        raise httpx.HTTPStatusError("not found", request=request, response=response)

    with pytest.raises(httpx.HTTPStatusError):
        with_retries(operation, "Immich GET /people", attempts=3)
