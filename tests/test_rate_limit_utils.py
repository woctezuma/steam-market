import unittest
from unittest import mock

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
