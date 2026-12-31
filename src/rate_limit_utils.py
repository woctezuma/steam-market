import math
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from src.market_types import RateLimits

RETRYABLE_HTTP_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_BACKOFF_SECONDS = 1.0
MAX_RETRY_BACKOFF_SECONDS = 30.0
_MAX_RETRIES_ERROR = "max_retries must be non-negative."
_RETRY_BACKOFF_ERROR = "retry_backoff_seconds must be finite and non-negative."


def validate_retry_options(
    max_retries: int,
    retry_backoff_seconds: float,
) -> None:
    if max_retries < 0:
        raise ValueError(_MAX_RETRIES_ERROR)
    if not math.isfinite(retry_backoff_seconds) or retry_backoff_seconds < 0:
        raise ValueError(_RETRY_BACKOFF_ERROR)


def is_retryable_status(status_code: int | None) -> bool:
    return status_code is None or status_code in RETRYABLE_HTTP_STATUS_CODES


def get_retry_backoff(
    attempt: int,
    base_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
) -> float:
    return min(
        MAX_RETRY_BACKOFF_SECONDS,
        base_seconds * (2 ** max(0, attempt)),
    )


class RateLimiter:
    def __init__(
        self,
        rate_limits: RateLimits,
        *,
        on_cooldown: Callable[[], None] | None = None,
    ) -> None:
        self.max_num_queries = rate_limits["max_num_queries"]
        self.cooldown = rate_limits["cooldown"]
        self.on_cooldown = on_cooldown
        self.query_count = 0
        self._additional_cooldown_callbacks: list[Callable[[], None]] = []

    @contextmanager
    def cooldown_callback(self, callback: Callable[[], None]) -> Iterator[None]:
        self._additional_cooldown_callbacks.append(callback)
        try:
            yield
        finally:
            self._additional_cooldown_callbacks.remove(callback)

    def before_query(self) -> None:
        if self.query_count >= self.max_num_queries:
            if self.on_cooldown is not None:
                self.on_cooldown()
            for callback in tuple(self._additional_cooldown_callbacks):
                callback()

            print(
                f"Number of queries {self.query_count} reached. Cooldown: {self.cooldown} seconds",
            )
            time.sleep(self.cooldown)
            self.query_count = 0

        self.query_count += 1
