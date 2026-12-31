import contextlib
import datetime
import io
import unittest
from decimal import Decimal
from unittest import mock

import pytest

from src import (
    creation_time_utils,
    market_arbitrage_utils,
)


class TestMarketArbitrageUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_determine_whether_booster_pack_was_crafted_at_least_once() -> None:
        assert (
            market_arbitrage_utils.determine_whether_booster_pack_was_crafted_at_least_once(
                {"next_creation_time": None},
            )
            is False
        )
        assert (
            market_arbitrage_utils.determine_whether_booster_pack_was_crafted_at_least_once(
                {"next_creation_time": "14 Sep @ 10:48pm"},
            )
            is True
        )

    @staticmethod
    def test_filter_out_badges_never_crafted() -> None:
        badge_data: dict[str, dict] = {
            "1": {"next_creation_time": "14 Sep @ 10:48pm"},
            "2": {"next_creation_time": None},
        }

        assert market_arbitrage_utils.filter_out_badges_never_crafted(
            badge_data,
            verbose=False,
        ) == {"1": {"next_creation_time": "14 Sep @ 10:48pm"}}

    @staticmethod
    def test_filter_out_badges_recently_crafted() -> None:
        next_creation_time = creation_time_utils.get_formatted_time(
            creation_time_utils.get_current_time() + datetime.timedelta(hours=1),
        )
        badge_data: dict[str, dict] = {
            "1": {"next_creation_time": None},
            "2": {"next_creation_time": next_creation_time},
        }

        assert market_arbitrage_utils.filter_out_badges_recently_crafted(
            badge_data,
            verbose=False,
        ) == {"1": {"next_creation_time": None}}

    @staticmethod
    def test_determine_whether_an_arbitrage_might_exist() -> None:
        assert (
            market_arbitrage_utils.determine_whether_an_arbitrage_might_exist(
                {"sell_price": Decimal("1.00"), "gem_price": Decimal("0.50")},
            )
            is True
        )
        assert (
            market_arbitrage_utils.determine_whether_an_arbitrage_might_exist(
                {"sell_price": Decimal("1.00"), "gem_price": Decimal("0.90")},
            )
            is False
        )
        assert (
            market_arbitrage_utils.determine_whether_an_arbitrage_might_exist(
                {"sell_price": Decimal("1.00")},
                user_chosen_price_threshold_in_euros=Decimal("0.50"),
            )
            is True
        )

        with pytest.raises(ValueError, match="No price threshold"):
            market_arbitrage_utils.determine_whether_an_arbitrage_might_exist(
                {"sell_price": Decimal("1.00")},
            )

    @staticmethod
    def test_determine_whether_sell_price_is_unknown() -> None:
        assert (
            market_arbitrage_utils.determine_whether_sell_price_is_unknown(
                {"sell_price": Decimal(-1)},
            )
            is True
        )
        assert (
            market_arbitrage_utils.determine_whether_sell_price_is_unknown(
                {"sell_price": Decimal(0)},
            )
            is True
        )
        assert (
            market_arbitrage_utils.determine_whether_sell_price_is_unknown(
                {"sell_price": Decimal("0.50")},
            )
            is False
        )

    @staticmethod
    def test_filter_out_badges_with_low_sell_price() -> None:
        badge_data = {
            "1": {"sell_price": Decimal("1.00"), "gem_price": Decimal("0.50")},
            "2": {"sell_price": Decimal("1.00"), "gem_price": Decimal("0.90")},
            "3": {"sell_price": Decimal(-1), "gem_price": Decimal("0.90")},
        }

        filtered = market_arbitrage_utils.filter_out_badges_with_low_sell_price(
            badge_data,
            verbose=False,
        )

        assert set(filtered) == {"1", "3"}

        market_arbitrage_utils.filter_out_badges_with_low_sell_price(
            badge_data,
            user_chosen_price_threshold_in_euros=Decimal("0.40"),
            category_name="emoticons",
            verbose=True,
        )

        assert (
            market_arbitrage_utils.filter_out_badges_with_low_sell_price(
                {"4": {"sell_price": Decimal("1.00")}},
                user_chosen_price_threshold_in_euros=Decimal("0.95"),
                verbose=False,
            )
            == {}
        )

    @staticmethod
    def test_find_badge_arbitrages() -> None:
        badge_data = {
            "1": {
                "gem_price": Decimal("0.50"),
                "listing_hash": "1-A Booster Pack",
                "name": "A",
                "gem_amount": 100,
                "sell_price": Decimal("1.00"),
            },
            "2": {
                "gem_price": Decimal("0.50"),
                "listing_hash": "2-B Booster Pack",
                "sell_price": Decimal("1.00"),
            },
            "3": {
                "gem_price": Decimal("0.50"),
                "listing_hash": "3-C Booster Pack",
                "sell_price": Decimal("1.00"),
            },
            "4": {
                "gem_price": Decimal("0.50"),
                "listing_hash": "4-D Booster Pack",
                "sell_price": Decimal("1.00"),
            },
        }
        market_order_dict = {
            "1-A Booster Pack": {
                "bid": Decimal("1.00"),
                "ask": Decimal("1.10"),
                "ask_volume": 5,
                "bid_volume": 7,
                "is_marketable": True,
            },
            "2-B Booster Pack": {
                "bid": Decimal("0.10"),
                "ask": Decimal("1.10"),
                "ask_volume": 5,
                "bid_volume": 7,
                "is_marketable": True,
            },
            "4-D Booster Pack": {
                "bid": Decimal("1.00"),
                "ask": Decimal("1.10"),
                "ask_volume": 5,
                "bid_volume": 7,
                "is_marketable": True,
            },
        }

        arbitrages = market_arbitrage_utils.find_badge_arbitrages(
            badge_data,
            market_order_dict,
            verbose=True,
        )

        assert set(arbitrages) == {"1-A Booster Pack", "4-D Booster Pack"}

        arbitrage = arbitrages["1-A Booster Pack"]
        assert arbitrage["app_id"] == "1"
        assert arbitrage["name"] == "A"
        assert arbitrage["gem_amount"] == 100
        assert arbitrage["profit"] == Decimal("0.37")
        assert arbitrage["bid_without_fee"] == Decimal("0.87")
        assert arbitrage["is_marketable"] is True

        assert arbitrages["4-D Booster Pack"]["name"] is None
        assert arbitrages["4-D Booster Pack"]["gem_amount"] is None

        with mock.patch(
            "src.market_arbitrage_utils.load_market_order_data",
            return_value=market_order_dict,
        ) as load_mock:
            arbitrages = market_arbitrage_utils.find_badge_arbitrages(badge_data)

        assert set(arbitrages) == {"1-A Booster Pack", "4-D Booster Pack"}
        load_mock.assert_called_once()

    @staticmethod
    def test_print_arbitrages() -> None:
        arbitrages = {
            "1-A Booster Pack": {
                "profit": Decimal("0.37"),
                "is_marketable": True,
                "gem_amount": 100,
                "gem_price_including_fee": Decimal("0.50"),
                "bid_without_fee": Decimal("0.87"),
                "bid_including_fee": Decimal("1.00"),
                "bid_volume": 7,
            },
            "2-B Booster Pack": {
                "profit": Decimal("0.20"),
                "is_marketable": False,
                "gem_amount": 100,
                "gem_price_including_fee": Decimal("0.50"),
                "bid_without_fee": Decimal("0.87"),
                "bid_including_fee": Decimal("1.00"),
                "bid_volume": 7,
            },
            "3-C Booster Pack": {
                "profit": Decimal("0.10"),
                "is_marketable": True,
                "gem_amount": None,
                "gem_price_including_fee": Decimal("0.50"),
                "bid_without_fee": Decimal("0.87"),
                "bid_including_fee": Decimal("1.00"),
                "bid_volume": 7,
            },
        }

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            market_arbitrage_utils.print_arbitrages(
                arbitrages,
                use_numbered_bullet_points=True,
            )

        output = buffer.getvalue()
        assert "1.   Profit: 0.37" in output
        assert "2-B Booster Pack" not in output
        assert "craft pack: None gems" in output

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            market_arbitrage_utils.print_arbitrages(
                arbitrages,
                use_hyperlink=True,
            )

        assert "[[store](https://store.steampowered.com/app/1/)" in buffer.getvalue()

    @staticmethod
    def test_convert_arbitrages_for_batch_create_then_sell() -> None:
        arbitrages = {
            "1-A Booster Pack": {
                "profit": Decimal("0.37"),
                "is_marketable": True,
                "bid_without_fee": Decimal("0.87"),
            },
            "2-B Booster Pack": {
                "profit": Decimal("0.20"),
                "is_marketable": False,
                "bid_without_fee": Decimal("0.87"),
            },
            "3-C Booster Pack": {
                "profit": Decimal("0.005"),
                "is_marketable": True,
                "bid_without_fee": Decimal("0.87"),
            },
        }

        assert market_arbitrage_utils.convert_arbitrages_for_batch_create_then_sell(
            arbitrages,
            verbose=False,
        ) == {"1-A Booster Pack": 87}

    @staticmethod
    def test_update_badge_arbitrages_with_latest_market_order_data() -> None:
        badge_data = {
            "1": {
                "gem_price": Decimal("0.50"),
                "listing_hash": "1-A Booster Pack",
                "sell_price": Decimal("1.00"),
            },
            "2": {
                "gem_price": Decimal("0.50"),
                "listing_hash": "2-B Booster Pack",
                "sell_price": Decimal("1.00"),
            },
        }
        arbitrage_data = {
            "1-A Booster Pack": {"is_marketable": True, "profit": Decimal("0.37")},
            "2-B Booster Pack": {"is_marketable": False, "profit": Decimal("0.20")},
        }
        market_order_dict = {
            "1-A Booster Pack": {
                "bid": Decimal("1.00"),
                "ask": Decimal("1.10"),
                "ask_volume": 5,
                "bid_volume": 7,
                "is_marketable": True,
            },
        }

        with mock.patch(
            "src.market_arbitrage_utils.load_market_order_data",
            return_value=market_order_dict,
        ) as load_mock:
            arbitrages = market_arbitrage_utils.update_badge_arbitrages_with_latest_market_order_data(
                badge_data,
                arbitrage_data,
                retrieve_market_orders_online=False,
            )

        assert set(arbitrages) == {"1-A Booster Pack"}
        load_mock.assert_called_once_with(
            badge_data={"1": badge_data["1"]},
            retrieve_market_orders_online=False,
            verbose=False,
        )

    @staticmethod
    def test_get_filtered_badge_data() -> None:
        badge_data = {
            "1": {
                "next_creation_time": None,
                "sell_price": Decimal("1.00"),
                "gem_price": Decimal("0.50"),
                "listing_hash": "1-A Booster Pack",
            },
            "2": {
                "next_creation_time": None,
                "sell_price": Decimal("1.00"),
                "gem_price": Decimal("0.90"),
                "listing_hash": "2-B Booster Pack",
            },
        }

        with mock.patch(
            "src.market_arbitrage_utils.load_aggregated_badge_data",
            return_value=badge_data,
        ) as load_mock:
            filtered = market_arbitrage_utils.get_filtered_badge_data(
                retrieve_listings_from_scratch=False,
            )

            assert set(filtered) == {"1"}

            filtered = market_arbitrage_utils.get_filtered_badge_data(
                retrieve_listings_from_scratch=False,
                check_ask_price=False,
            )

            assert set(filtered) == {"1", "2"}

            filtered = market_arbitrage_utils.get_filtered_badge_data(
                retrieve_listings_from_scratch=False,
                check_ask_price=False,
                quick_check_with_tracked_booster_packs=True,
            )

            assert filtered == {}

        load_mock.assert_called_with(
            retrieve_listings_from_scratch=False,
            enforced_sack_of_gems_price=None,
            minimum_allowed_sack_of_gems_price=None,
            from_javascript=False,
        )
