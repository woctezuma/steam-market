import math
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC
from email.utils import parsedate_to_datetime

from src.market_types import RateLimits

RETRYABLE_HTTP_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
DEFAULT_MAX_RETRIES = 2
MAX_RETRY_COUNT = 5
DEFAULT_RETRY_BACKOFF_SECONDS = 1.0
MAX_RETRY_BACKOFF_SECONDS = 30.0
MAX_RETRY_DELAY_SECONDS = 300.0
_MAX_RETRIES_ERROR = "max_retries must be a non-negative integer."
_MAX_RETRY_COUNT_ERROR = f"max_retries must not exceed {MAX_RETRY_COUNT}."
_RETRY_BACKOFF_ERROR = "retry_backoff_seconds must be finite and non-negative."


def validate_retry_options(
    max_retries: int,
    retry_backoff_seconds: float,
) -> None:
    if type(max_retries) is not int or max_retries < 0:
        raise ValueError(_MAX_RETRIES_ERROR)
    if max_retries > MAX_RETRY_COUNT:
        raise ValueError(_MAX_RETRY_COUNT_ERROR)
    if not math.isfinite(retry_backoff_seconds) or retry_backoff_seconds < 0:
        raise ValueError(_RETRY_BACKOFF_ERROR)


def is_retryable_status(status_code: int | None) -> bool:
    return status_code is None or status_code in RETRYABLE_HTTP_STATUS_CODES


def parse_retry_after(value: str | None, *, now: float | None = None) -> float | None:
    if value is None:
        return None

    try:
        seconds = int(value)
    except (TypeError, ValueError):
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            retry_at_timestamp = retry_at.timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            return None
        current_time = time.time() if now is None else now
        if not math.isfinite(current_time):
            return None
        delay = retry_at_timestamp - current_time
        return max(0.0, delay) if math.isfinite(delay) else None

    if seconds < 0:
        return None
    try:
        return float(seconds)
    except OverflowError:
        return None


def get_retry_backoff(
    attempt: int,
    base_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
    *,
    retry_after_seconds: float | None = None,
) -> float:
    backoff = min(
        MAX_RETRY_BACKOFF_SECONDS,
        base_seconds * (2 ** max(0, attempt)),
    )
    if (
        retry_after_seconds is not None
        and math.isfinite(retry_after_seconds)
        and retry_after_seconds >= 0
    ):
        return min(
            MAX_RETRY_DELAY_SECONDS,
            max(backoff, retry_after_seconds),
        )
    return backoff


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
