from __future__ import annotations

import logging
import time
from collections.abc import Callable

import httpx

LOGGER = logging.getLogger(__name__)


class RetryExhaustedError(RuntimeError):
    """Raised when an operation kept failing until its retry budget ran out.

    httpx renders both connect and read timeouts as the bare string "timed out",
    so the original exception type is kept here to keep the two distinguishable
    in logs.
    """

    def __init__(self, label: str, attempts: int, cause: Exception) -> None:
        super().__init__(
            f"{label} failed after {attempts} attempt(s): {type(cause).__name__}: {cause}"
        )
        self.label = label
        self.attempts = attempts
        self.cause = cause


def with_retries[T](operation: Callable[[], T], label: str, attempts: int = 3) -> T:
    delay = 0.5
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last = exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in {429, 500, 502, 503, 504}:
                raise
            last = exc
        if attempt < attempts:
            LOGGER.debug("%s failed on attempt %s; retrying", label, attempt)
            time.sleep(delay)
            delay *= 2
    assert last is not None
    raise RetryExhaustedError(label, attempts, last) from last
