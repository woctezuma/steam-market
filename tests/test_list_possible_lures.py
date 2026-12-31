import unittest
from decimal import Decimal
from unittest import mock

from src import (
    list_possible_lures,
    transaction_fee,
)


class TestListPossibleLuresMethods(unittest.TestCase):
    @staticmethod
    def test_filter_app_ids_with_potential_profit() -> None:
        filtered = list_possible_lures.filter_app_ids_with_potential_profit(
            ["1", "2"],
            {"1": Decimal("1.00"), "2": Decimal("0.10")},
            {"1": 100, "2": 1200},
            gem_sack_price_in_euros=Decimal("0.40"),
            verbose=False,
        )

        assert filtered == ["1"]

    @staticmethod
    def test_remove_app_ids_previously_processed() -> None:
        assert list_possible_lures.remove_app_ids_previously_processed(
            ["10", "2", "1"],
            ["2"],
            verbose=False,
        ) == ["1", "10"]
        assert list_possible_lures.remove_app_ids_previously_processed(
            ["1"],
            verbose=False,
        ) == ["1"]

    @staticmethod
    def test_get_gem_amount_for_a_booster_pack() -> None:
        gem_amounts = list_possible_lures.get_gem_amount_for_a_booster_pack(
            ["220", "999999999"],
        )

        assert gem_amounts["220"] == 750
        assert gem_amounts["999999999"] == 9999


class TestListPossibleLuresDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_app_ids_of_interest() -> None:
        with mock.patch(
            "src.list_possible_lures.load_next_creation_time_data",
            return_value={"1": "t", "2": "t2"},
        ):
            assert list_possible_lures.get_app_ids_of_interest() == ["1", "2"]

    @staticmethod
    def test_get_sell_prices_without_fee() -> None:
        all_listings = {
            "1-A Booster Pack": {"sell_price": 100},
            "2-B Booster Pack": {"sell_price": 50},
            "3-C Booster Pack": {"sell_price": 70},
        }

        with mock.patch(
            "src.list_possible_lures.load_all_listings",
            return_value=all_listings,
        ):
            sell_prices = list_possible_lures.get_sell_prices_without_fee(["1", "2"])

            assert set(sell_prices) == {"1", "2"}
            assert sell_prices["1"] == transaction_fee.compute_sell_price_without_fee(
                Decimal("1.00"),
            )

            sell_prices = list_possible_lures.get_sell_prices_without_fee(
                ["1"],
                price_offset_in_euros=Decimal("0.1"),
            )

            assert sell_prices["1"] == transaction_fee.compute_sell_price_without_fee(
                Decimal("0.90"),
            )
