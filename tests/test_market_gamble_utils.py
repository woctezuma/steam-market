import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from src import (
    json_utils,
    market_gamble_utils,
    utils,
)


class TestMarketGambleUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_count_listing_hashes_per_app_id() -> None:
        all_listings: dict[str, dict] = {
            "290970-1849 Booster Pack": {},
            "290970-1849 Profile Background": {},
            "440-TF2 Booster Pack": {},
        }

        assert market_gamble_utils.count_listing_hashes_per_app_id(all_listings) == {
            "290970": 2,
            "440": 1,
        }

    @staticmethod
    def test_enumerate_item_rarity_patterns() -> None:
        patterns = market_gamble_utils.enumerate_item_rarity_patterns(
            {"1": 3, "2": 1},
            {"1": 2},
            {"3": 5},
        )

        assert patterns == {
            "1": {"common": 3, "uncommon": 2, "rare": None},
            "2": {"common": 1, "uncommon": None, "rare": None},
            "3": {"common": None, "uncommon": None, "rare": 5},
        }


class TestMarketGambleUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_update_all_listings_for_foil_cards() -> None:
        with mock.patch(
            "src.market_gamble_utils.update_all_listings",
        ) as update_mock:
            market_gamble_utils.update_all_listings_for_foil_cards(start_index=5)

        assert update_mock.call_count == 1
        assert update_mock.call_args.kwargs["start_index"] == 5

    @staticmethod
    def test_update_all_listings_for_profile_backgrounds_and_emoticons() -> None:
        with mock.patch(
            "src.market_gamble_utils.update_all_listings",
        ) as update_mock:
            market_gamble_utils.update_all_listings_for_profile_backgrounds(
                rarity="uncommon",
            )
            market_gamble_utils.update_all_listings_for_emoticons(rarity="rare")

        assert update_mock.call_count == 2
        assert update_mock.call_args_list[0].kwargs["rarity"] == "uncommon"
        assert update_mock.call_args_list[1].kwargs["rarity"] == "rare"

    @staticmethod
    def test_update_all_listings_for_items_other_than_cards() -> None:
        with (
            mock.patch(
                "src.market_gamble_utils.update_all_listings_for_profile_backgrounds",
            ) as backgrounds_mock,
            mock.patch(
                "src.market_gamble_utils.update_all_listings_for_emoticons",
            ) as emoticons_mock,
        ):
            market_gamble_utils.update_all_listings_for_items_other_than_cards(
                rarity="common",
            )

        backgrounds_mock.assert_called_once_with(
            tag_drop_rate_str=None,
            rarity="common",
        )
        emoticons_mock.assert_called_once_with(
            tag_drop_rate_str=None,
            rarity="common",
        )

    @staticmethod
    def test_get_listings() -> None:
        all_listings = market_gamble_utils.get_listings(
            utils.get_listing_output_file_name(),
        )

        assert all_listings

        with mock.patch(
            "src.market_gamble_utils.update_all_listings_for_items_other_than_cards",
        ) as update_mock:
            market_gamble_utils.get_listings(
                utils.get_listing_output_file_name(),
                retrieve_listings_from_scratch=True,
            )

        update_mock.assert_called_once_with(rarity="common")

    @staticmethod
    def test_filter_out_candidates_whose_ask_price_is_below_threshold() -> None:
        all_listings = {"1-A Booster Pack": {"sell_price": 100}}
        item_rarity_patterns = {"1": {"common": 2, "uncommon": 1, "rare": 0}}

        filtered = market_gamble_utils.filter_out_candidates_whose_ask_price_is_below_threshold(
            all_listings,
            item_rarity_patterns,
            gem_price_in_euros=Decimal("0.0004"),
            drop_rate_estimates_for_common_rarity={},
            verbose=False,
        )

        assert filtered == {}

        filtered = market_gamble_utils.filter_out_candidates_whose_ask_price_is_below_threshold(
            all_listings,
            item_rarity_patterns,
            price_threshold_in_cents=Decimal(50),
            gem_price_in_euros=Decimal("0.0004"),
            drop_rate_estimates_for_common_rarity={},
            verbose=False,
        )

        assert set(filtered) == {"1-A Booster Pack"}

        filtered = market_gamble_utils.filter_out_candidates_whose_ask_price_is_below_threshold(
            all_listings,
            item_rarity_patterns,
            price_threshold_in_cents=Decimal(200),
            gem_price_in_euros=Decimal("0.0004"),
            drop_rate_estimates_for_common_rarity={},
            verbose=False,
        )

        assert filtered == {}

        filtered = market_gamble_utils.filter_out_candidates_whose_ask_price_is_below_threshold(
            all_listings,
            item_rarity_patterns,
            gem_price_in_euros=Decimal("0.0004"),
            drop_rate_estimates_for_common_rarity={(2, 1, 0): 0.5},
            verbose=False,
        )

        assert filtered == {}

        filtered = market_gamble_utils.filter_out_candidates_whose_ask_price_is_below_threshold(
            all_listings,
            item_rarity_patterns,
            category_name="emoticons",
            verbose=False,
        )

        assert isinstance(filtered, dict)

    @staticmethod
    def test_get_listings_with_other_rarity_tags() -> None:
        all_listings_for_uncommon, all_listings_for_rare = (
            market_gamble_utils.get_listings_with_other_rarity_tags(
                look_for_profile_backgrounds=True,
            )
        )

        assert all_listings_for_uncommon
        assert all_listings_for_rare

        all_listings_for_uncommon, all_listings_for_rare = (
            market_gamble_utils.get_listings_with_other_rarity_tags(
                look_for_profile_backgrounds=False,
            )
        )

        assert all_listings_for_uncommon
        assert all_listings_for_rare

        with mock.patch(
            "src.market_gamble_utils.update_all_listings_for_items_other_than_cards",
        ) as update_mock:
            market_gamble_utils.get_listings_with_other_rarity_tags(
                look_for_profile_backgrounds=True,
                retrieve_listings_with_another_rarity_tag_from_scratch=True,
            )

        assert update_mock.call_count == 2

    @staticmethod
    def test_get_market_orders() -> None:
        filtered_badge_data = {
            "1": {"listing_hash": "1-A Booster Pack"},
            "2": {"listing_hash": "2-B Booster Pack"},
        }

        with tempfile.TemporaryDirectory() as tmp_dir:
            market_order_file = str(Path(tmp_dir) / "market_orders.json")
            json_utils.save_json(
                {
                    "1-A Booster Pack": {"bid": Decimal("0.5")},
                    "3-C Booster Pack": {"bid": Decimal("0.7")},
                },
                market_order_file,
            )

            market_order_dict = market_gamble_utils.get_market_orders(
                filtered_badge_data,
                retrieve_market_orders_online=False,
                focus_on_listing_hashes_never_seen_before=False,
                listing_details_output_file_name="unused.json",
                market_order_output_file_name=market_order_file,
            )

            assert set(market_order_dict) == {"1-A Booster Pack"}

            with mock.patch(
                "src.market_gamble_utils.download_market_order_data_batch",
                return_value={
                    "1-A Booster Pack": {"bid": Decimal("0.5")},
                    "2-B Booster Pack": {"bid": Decimal("0.6")},
                },
            ) as download_mock:
                market_order_dict = market_gamble_utils.get_market_orders(
                    filtered_badge_data,
                    retrieve_market_orders_online=True,
                    focus_on_listing_hashes_never_seen_before=True,
                    listing_details_output_file_name="unused.json",
                    market_order_output_file_name=market_order_file,
                )

            assert set(market_order_dict) == {
                "1-A Booster Pack",
                "2-B Booster Pack",
            }
            download_mock.assert_called_once()
            assert download_mock.call_args.args[0] == {
                "2": {"listing_hash": "2-B Booster Pack"},
            }
