import unittest
from unittest import mock

import pytest

from src import (
    rate_limit_utils,
)


class TestRateLimiterMethods(unittest.TestCase):
    @staticmethod
    def test_cooldown_happens_before_the_next_query() -> None:
        events: list[object] = []
        limiter = rate_limit_utils.RateLimiter(
            {"max_num_queries": 2, "cooldown": 10},
            on_cooldown=lambda: events.append("save"),
        )

        with mock.patch(
            "src.rate_limit_utils.time.sleep",
            side_effect=lambda seconds: events.append(("sleep", seconds)),
        ):
            for _ in range(3):
                limiter.before_query()
                events.append("query")

        assert events == [
            "query",
            "query",
            "save",
            ("sleep", 10),
            "query",
        ]
        assert limiter.query_count == 1

    @staticmethod
    def test_no_cooldown_is_needed_after_the_final_query() -> None:
        limiter = rate_limit_utils.RateLimiter(
            {"max_num_queries": 1, "cooldown": 10},
        )

        with mock.patch("src.rate_limit_utils.time.sleep") as sleep_mock:
            limiter.before_query()

        sleep_mock.assert_not_called()
        assert limiter.query_count == 1

    @staticmethod
    def test_temporary_cooldown_callbacks_are_shared_and_removed() -> None:
        events: list[object] = []
        limiter = rate_limit_utils.RateLimiter(
            {"max_num_queries": 1, "cooldown": 0},
            on_cooldown=lambda: events.append("base"),
        )
        with mock.patch("src.rate_limit_utils.time.sleep"):
            with limiter.cooldown_callback(lambda: events.append("shared")):
                limiter.before_query()
                limiter.before_query()
            limiter.before_query()

        assert events == ["base", "shared", "base"]
        assert limiter.query_count == 1

    @staticmethod
    def test_retry_backoff_is_bounded() -> None:
        assert rate_limit_utils.get_retry_backoff(0, 0.5) == 0.5
        assert rate_limit_utils.get_retry_backoff(1, 0.5) == 1.0
        assert rate_limit_utils.get_retry_backoff(20, 0.5) == 30.0
        assert (
            rate_limit_utils.get_retry_backoff(
                0,
                0.5,
                retry_after_seconds=1e100,
            )
            == rate_limit_utils.MAX_RETRY_DELAY_SECONDS
        )
        assert (
            rate_limit_utils.get_retry_backoff(
                0,
                0.5,
                retry_after_seconds=7.0,
            )
            == 7.0
        )
        assert (
            rate_limit_utils.get_retry_backoff(
                1,
                0.5,
                retry_after_seconds=0.25,
            )
            == 1.0
        )
        assert (
            rate_limit_utils.get_retry_backoff(
                0,
                0.5,
                retry_after_seconds=float("nan"),
            )
            == 0.5
        )
        assert rate_limit_utils.is_retryable_status(429)
        assert rate_limit_utils.is_retryable_status(500)
        assert not rate_limit_utils.is_retryable_status(404)
        assert rate_limit_utils.is_retryable_status(None)

    @staticmethod
    def test_retry_after_accepts_delta_seconds_and_http_dates() -> None:
        http_date = "Wed, 21 Oct 2015 07:28:00 GMT"
        assert rate_limit_utils.parse_retry_after(None) is None
        assert rate_limit_utils.parse_retry_after("7") == 7.0
        assert rate_limit_utils.parse_retry_after(http_date, now=1445412475) == 5.0
        assert rate_limit_utils.parse_retry_after(http_date, now=1445412485) == 0.0
        naive_http_date = "Wed, 21 Oct 2015 07:28:00 -0000"
        assert (
            rate_limit_utils.parse_retry_after(naive_http_date, now=1445412475) == 5.0
        )
        assert rate_limit_utils.parse_retry_after("-1") is None
        assert rate_limit_utils.parse_retry_after("invalid") is None
        assert rate_limit_utils.parse_retry_after(str(10**1000)) is None
        assert rate_limit_utils.parse_retry_after(http_date, now=float("nan")) is None

        huge_delta = rate_limit_utils.parse_retry_after(str(10**100))
        assert huge_delta == 1e100
        assert (
            rate_limit_utils.get_retry_backoff(
                0,
                0.5,
                retry_after_seconds=huge_delta,
            )
            == rate_limit_utils.MAX_RETRY_DELAY_SECONDS
        )

        far_future_delay = rate_limit_utils.parse_retry_after(
            "Fri, 01 Jan 2100 00:00:00 GMT",
            now=0.0,
        )
        assert far_future_delay is not None
        assert far_future_delay > rate_limit_utils.MAX_RETRY_DELAY_SECONDS
        assert (
            rate_limit_utils.get_retry_backoff(
                0,
                0.5,
                retry_after_seconds=far_future_delay,
            )
            == rate_limit_utils.MAX_RETRY_DELAY_SECONDS
        )

    @staticmethod
    def test_invalid_retry_options_are_rejected() -> None:
        with pytest.raises(ValueError, match="non-negative"):
            rate_limit_utils.validate_retry_options(-1, 1.0)
        with pytest.raises(ValueError, match="non-negative"):
            rate_limit_utils.validate_retry_options(1.5, 1.0)
        with pytest.raises(ValueError, match="must not exceed"):
            rate_limit_utils.validate_retry_options(
                rate_limit_utils.MAX_RETRY_COUNT + 1,
                1.0,
            )
        with pytest.raises(ValueError, match="finite and non-negative"):
            rate_limit_utils.validate_retry_options(1, -0.1)
        with pytest.raises(ValueError, match="finite and non-negative"):
            rate_limit_utils.validate_retry_options(1, float("nan"))
