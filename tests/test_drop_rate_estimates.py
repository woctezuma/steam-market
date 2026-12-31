import unittest

from src import (
    drop_rate_estimates,
)


class TestDropRateEstimatesMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert drop_rate_estimates.main() is True


class TestDropRateEstimatesDeepMethods(unittest.TestCase):
    @staticmethod
    def test_verbose_outputs() -> None:
        estimates_by_category = drop_rate_estimates.get_drop_rate_estimates(
            verbose=True,
        )

        assert "badges" in estimates_by_category

        estimates = (
            drop_rate_estimates.get_drop_rate_estimates_based_on_item_rarity_pattern(
                verbose=True,
            )
        )

        assert drop_rate_estimates.get_drop_rate_field() in estimates
