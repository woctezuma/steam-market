import unittest

from src import (
    api_utils,
)


class TestApiUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_get_rate_limits() -> None:
        assert api_utils.get_rate_limits(
            "market_search",
            has_secured_cookie=True,
        ) == {"max_num_queries": 50, "cooldown": 70}
        assert api_utils.get_rate_limits("market_search") == {
            "max_num_queries": 25,
            "cooldown": 310,
        }
        assert api_utils.get_rate_limits(
            "market_listing",
            has_secured_cookie=True,
        ) == {"max_num_queries": 25, "cooldown": 190}
        assert api_utils.get_rate_limits("market_order")["max_num_queries"] == 25
