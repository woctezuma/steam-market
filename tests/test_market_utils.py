import unittest
from decimal import Decimal
from unittest import mock

import pytest

from src import (
    market_utils,
)


class TestMarketUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_load_aggregated_badge_data() -> None:
        aggregated_badge_data = market_utils.load_aggregated_badge_data()

        assert aggregated_badge_data


class TestMarketUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_determine_whether_listing_hash_is_dubious() -> None:
        assert market_utils.determine_whether_listing_hash_is_dubious(
            "362680-Fran Bow #Economy_TradingCards_ItemType_BoosterPack",
        )
        assert not market_utils.determine_whether_listing_hash_is_dubious(
            "290970-1849 Booster Pack",
        )

    @staticmethod
    def test_filter_out_dubious_listing_hashes() -> None:
        all_listings: dict[str, dict] = {
            "290970-1849 Booster Pack": {},
            "362680-Fran Bow #Economy_TradingCards_ItemType_BoosterPack": {},
        }

        filtered = market_utils.filter_out_dubious_listing_hashes(
            all_listings,
            verbose=False,
        )

        assert set(filtered) == {"290970-1849 Booster Pack"}

        market_utils.filter_out_dubious_listing_hashes(all_listings, verbose=True)

    @staticmethod
    def test_match_badges_with_listing_hashes() -> None:
        badge_creation_details = {
            "1": {"name": "A"},
            "2": {"name": "B"},
            "3": {"name": "C"},
        }
        all_listings: dict[str, dict] = {"1-A Booster Pack": {}, "X-B Booster Pack": {}}

        matches = market_utils.match_badges_with_listing_hashes(
            badge_creation_details,
            all_listings,
            verbose=True,
        )

        assert matches == {
            "1": "1-A Booster Pack",
            "2": "X-B Booster Pack",
            "3": None,
        }

    @staticmethod
    def test_aggregate_badge_data() -> None:
        badge_creation_details = {
            "1": {"name": "A", "gem_value": 100},
            "2": {"name": "B", "gem_value": 200, "next_creation_time": "t"},
            "3": {"name": "C", "gem_value": 300},
        }
        badge_matches = {
            "1": "1-A Booster Pack",
            "2": "2-B Booster Pack",
            "3": None,
        }
        all_listings = {
            "1-A Booster Pack": {"sell_price": 100},
            "2-B Booster Pack": {"sell_price": 50},
        }

        aggregated = market_utils.aggregate_badge_data(
            badge_creation_details,
            badge_matches,
            all_listings=all_listings,
            enforced_sack_of_gems_price=Decimal("0.40"),
        )

        assert set(aggregated) == {"1", "2"}
        assert aggregated["1"]["gem_price"] == Decimal("0.0400")
        assert aggregated["1"]["sell_price"] == Decimal("1.00")
        assert aggregated["1"]["next_creation_time"] is None
        assert aggregated["2"]["next_creation_time"] == "t"

        aggregated = market_utils.aggregate_badge_data(
            badge_creation_details,
            badge_matches,
            all_listings=all_listings,
            enforced_sack_of_gems_price=Decimal("0.40"),
            minimum_allowed_sack_of_gems_price=Decimal("0.50"),
        )

        assert aggregated["1"]["gem_price"] == Decimal("0.0500")

        with pytest.raises(ValueError, match="non-positive"):
            market_utils.aggregate_badge_data(
                badge_creation_details,
                badge_matches,
                all_listings=all_listings,
                enforced_sack_of_gems_price=Decimal(0),
            )

    @staticmethod
    def test_load_aggregated_badge_data() -> None:
        aggregated = market_utils.load_aggregated_badge_data(
            enforced_sack_of_gems_price=Decimal("0.40"),
        )

        assert aggregated

        with mock.patch("src.market_utils.update_all_listings") as update_mock:
            market_utils.load_aggregated_badge_data(
                retrieve_listings_from_scratch=True,
                enforced_sack_of_gems_price=Decimal("0.40"),
            )

        update_mock.assert_called_once_with()

    @staticmethod
    def test_populate_random_samples_of_badge_data() -> None:
        badge_data = {
            "1": {"listing_hash": "1-A Booster Pack"},
            "2": {"listing_hash": "2-B Booster Pack"},
        }

        with mock.patch(
            "src.market_utils.get_item_nameid_batch",
        ) as batch_mock:
            assert market_utils.populate_random_samples_of_badge_data(
                badge_data,
                num_samples=1,
            )

            assert len(batch_mock.call_args.args[0]) == 1

            assert market_utils.populate_random_samples_of_badge_data(
                badge_data,
                num_samples=50,
            )

            assert len(batch_mock.call_args.args[0]) == 2

    @staticmethod
    def test_main() -> None:
        with (
            mock.patch(
                "src.market_utils.load_aggregated_badge_data",
                return_value={},
            ),
            mock.patch(
                "src.market_utils.populate_random_samples_of_badge_data",
            ) as populate_mock,
            mock.patch("src.market_utils.get_item_nameid_batch") as batch_mock,
            mock.patch("src.market_utils.load_all_listings", return_value={}),
        ):
            assert market_utils.main(populate_all_item_name_ids=False) is True
            populate_mock.assert_called_once()

            assert market_utils.main(populate_all_item_name_ids=True) is True
            batch_mock.assert_called_once()
