import contextlib
import io
import unittest
from decimal import Decimal
from unittest import mock

from src import (
    market_buzz_utils,
)


class TestMarketBuzzUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_filter_listings() -> None:
        all_listings = {
            "1-A Booster Pack": {"sell_price": 100, "sell_listings": 30},
            "2-B Booster Pack": {"sell_price": 200, "sell_listings": 5},
            "3-C Booster Pack": {"sell_price": 300, "sell_listings": 25},
            "4-D Booster Pack": {"sell_price": 10, "sell_listings": 100},
        }

        filtered = market_buzz_utils.filter_listings(all_listings, verbose=False)

        assert filtered == ["3-C Booster Pack", "1-A Booster Pack"]

        unfiltered = market_buzz_utils.filter_listings(
            all_listings,
            min_sell_price=0,
            min_num_listings=0,
            verbose=False,
        )

        assert unfiltered == [
            "3-C Booster Pack",
            "2-B Booster Pack",
            "1-A Booster Pack",
            "4-D Booster Pack",
        ]

    @staticmethod
    def test_convert_to_badges() -> None:
        listing_hashes = ["290970-1849 Booster Pack", "440-TF2 Booster Pack"]

        assert market_buzz_utils.convert_to_badges(listing_hashes) == {
            "290970": {"listing_hash": "290970-1849 Booster Pack"},
            "440": {"listing_hash": "440-TF2 Booster Pack"},
        }
        assert market_buzz_utils.convert_to_badges(
            listing_hashes,
            max_num_badges=1,
        ) == {"290970": {"listing_hash": "290970-1849 Booster Pack"}}

    @staticmethod
    def test_filter_out_unmarketable_packs() -> None:
        market_order_dict = {
            "1-A": {"is_marketable": True},
            "2-B": {"is_marketable": False},
            "3-C": {},
        }

        marketable, unknown = market_buzz_utils.filter_out_unmarketable_packs(
            market_order_dict,
        )

        assert set(marketable) == {"1-A"}
        assert set(unknown) == {"3-C"}

    @staticmethod
    def test_sort_according_to_buzz() -> None:
        market_order_dict = {
            "1-A": {"is_marketable": True, "bid": Decimal("0.10")},
            "2-B": {"is_marketable": True, "bid": Decimal("0.30")},
            "3-C": {"is_marketable": False, "bid": Decimal("9.99")},
        }

        assert market_buzz_utils.sort_according_to_buzz(market_order_dict) == [
            "2-B",
            "1-A",
        ]


class TestMarketBuzzUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_print_packs_with_high_buzz() -> None:
        market_order_dict = {
            "1-A Booster Pack": {"bid": Decimal("0.50"), "bid_volume": 7},
        }

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            market_buzz_utils.print_packs_with_high_buzz(
                ["1-A Booster Pack"],
                market_order_dict,
                item_rarity_patterns_per_app_id={
                    "1": {"common": 2, "uncommon": 1, "rare": 0},
                },
            )

        output = buffer.getvalue()
        assert "rarity pattern C/UC/R: 2/1/0 items" in output
        assert "[[store](https://store.steampowered.com/app/1/)" in output

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            market_buzz_utils.print_packs_with_high_buzz(
                ["1-A Booster Pack"],
                market_order_dict,
                item_rarity_patterns_per_app_id={},
                category_name="emoticons",
            )

        output = buffer.getvalue()
        assert "rarity pattern" not in output
        assert "1-A Booster Pack" in output

    @staticmethod
    def test_fill_in_badge_data_with_data_from_steam_card_exchange() -> None:
        all_listings = {
            "1-A Booster Pack": {"sell_price": 100},
            "2-B Booster Pack": {"sell_price": 50},
        }

        with (
            mock.patch(
                "src.market_buzz_utils.parse_data_from_steam_card_exchange",
                return_value={"1": {"name": "A", "gem_amount": Decimal(2000)}},
            ),
            mock.patch(
                "src.market_buzz_utils.get_gem_price",
                return_value=Decimal("0.0004"),
            ) as gem_price_mock,
        ):
            badge_data = (
                market_buzz_utils.fill_in_badge_data_with_data_from_steam_card_exchange(
                    all_listings,
                )
            )

        assert badge_data["1"]["name"] == "A"
        assert badge_data["1"]["gem_amount"] == Decimal(2000)
        assert badge_data["1"]["gem_price"] == Decimal("0.8000")
        assert badge_data["1"]["sell_price"] == Decimal("1.00")
        assert badge_data["2"]["name"] is None
        assert badge_data["2"]["gem_amount"] == 1200
        assert (
            gem_price_mock.call_args.kwargs["retrieve_gem_price_from_scratch"] is True
        )

        with (
            mock.patch(
                "src.market_buzz_utils.parse_data_from_steam_card_exchange",
                return_value={},
            ),
            mock.patch(
                "src.market_buzz_utils.get_gem_price",
                return_value=Decimal("0.0004"),
            ) as gem_price_mock,
        ):
            market_buzz_utils.fill_in_badge_data_with_data_from_steam_card_exchange(
                all_listings,
                enforced_sack_of_gems_price=Decimal("0.40"),
                minimum_allowed_sack_of_gems_price=Decimal("0.50"),
            )

        assert (
            gem_price_mock.call_args.kwargs["retrieve_gem_price_from_scratch"] is False
        )
