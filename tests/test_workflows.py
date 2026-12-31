import unittest
from decimal import Decimal
from unittest import mock

import market_arbitrage_with_foil_cards
import market_buzz_detector
import market_gamble_detector


class TestFoilWorkflow(unittest.TestCase):
    @staticmethod
    def test_apply_workflow() -> None:
        listing_hash = "1-A (Foil)"
        listing = {"sell_price": 10, "sell_listings": 1}
        listing_details = {listing_hash: {"item_type_no": 15}}

        with mock.patch.multiple(
            market_arbitrage_with_foil_cards,
            get_listings_for_foil_cards=mock.Mock(
                return_value={listing_hash: listing},
            ),
            group_listing_hashes_by_app_id=mock.Mock(
                return_value={"1": [listing_hash]},
            ),
            find_cheapest_listing_hashes=mock.Mock(return_value=[listing_hash]),
            build_dictionary_of_representative_listing_hashes=mock.Mock(
                return_value={},
            ),
            find_representative_listing_hashes=mock.Mock(
                return_value=[listing_hash],
            ),
            find_eligible_listing_hashes=mock.Mock(return_value=[listing_hash]),
            filter_listings_with_arbitrary_price_threshold=mock.Mock(
                return_value=[listing_hash],
            ),
            propagate_filter_to_representative_listing_hashes=mock.Mock(
                return_value=[listing_hash],
            ),
            filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id=mock.Mock(
                return_value=[listing_hash],
            ),
            get_item_nameid_batch=mock.Mock(return_value={}),
            load_all_listing_details=mock.Mock(return_value=listing_details),
            download_missing_goo_details=mock.Mock(return_value={"1": 100}),
            find_app_ids_with_unknown_item_type_for_their_representatives=mock.Mock(
                return_value=[],
            ),
            find_listing_hashes_with_unknown_goo_value=mock.Mock(return_value=[]),
            discard_necessarily_unrewarding_app_ids=mock.Mock(return_value=[]),
            determine_whether_an_arbitrage_might_exist_for_foil_cards=mock.Mock(
                return_value={},
            ),
            print_arbitrages_for_foil_cards=mock.Mock(),
        ):
            result = market_arbitrage_with_foil_cards.apply_workflow_for_foil_cards(
                retrieve_listings_from_scratch=False,
                enforced_sack_of_gems_price=Decimal("0.40"),
                verbose=False,
            )

            assert (
                market_arbitrage_with_foil_cards.get_item_nameid_batch.call_args.kwargs[
                    "require_goo_metadata"
                ]
                is True
            )
            assert (
                market_arbitrage_with_foil_cards.download_missing_goo_details.call_args.kwargs[
                    "all_listing_details"
                ]
                == listing_details
            )
            assert (
                market_arbitrage_with_foil_cards.determine_whether_an_arbitrage_might_exist_for_foil_cards.call_args.kwargs[
                    "all_listing_details"
                ]
                == listing_details
            )

        assert result is True


class TestBuzzWorkflow(unittest.TestCase):
    @staticmethod
    def test_apply_workflow() -> None:
        listing_hash = "1-A Booster Pack"
        all_listings = {listing_hash: {"sell_price": 100, "sell_listings": 5}}
        badge_data = {"1": {"listing_hash": listing_hash}}
        order = {"bid": Decimal("1.00"), "bid_volume": 1, "is_marketable": True}
        market_orders = {listing_hash: order}

        with mock.patch.multiple(
            market_buzz_detector,
            update_all_listings=mock.Mock(),
            load_all_listings=mock.Mock(return_value=all_listings),
            filter_out_dubious_listing_hashes=mock.Mock(
                side_effect=lambda listings: listings,
            ),
            fill_in_badge_data_with_data_from_steam_card_exchange=mock.Mock(
                return_value=badge_data,
            ),
            filter_listings=mock.Mock(return_value=[listing_hash]),
            filter_out_badges_with_low_sell_price=mock.Mock(
                return_value=badge_data,
            ),
            get_item_nameid_batch=mock.Mock(return_value={}),
            load_market_order_data=mock.Mock(return_value=market_orders),
            filter_out_unmarketable_packs=mock.Mock(
                return_value=(market_orders, {}),
            ),
            sort_according_to_buzz=mock.Mock(return_value=[listing_hash]),
            print_packs_with_high_buzz=mock.Mock(),
            find_badge_arbitrages=mock.Mock(return_value={}),
            print_arbitrages=mock.Mock(),
        ):
            for use_constant_threshold in (False, True):
                market_buzz_detector.apply_workflow(
                    retrieve_listings_from_scratch=use_constant_threshold,
                    use_a_constant_price_threshold=use_constant_threshold,
                    verbose=False,
                )


class TestGambleWorkflow(unittest.TestCase):
    @staticmethod
    def test_apply_workflow() -> None:
        listing_hash = "1-A"
        all_listings = {listing_hash: {"sell_price": 100}}
        badge_data = {"dummy": {"listing_hash": listing_hash}}
        rarity_patterns = {"1": {"common": 1, "uncommon": 1, "rare": 1}}
        order = {"bid": Decimal("1.00"), "bid_volume": 1, "is_marketable": True}
        market_orders = {listing_hash: order}

        with mock.patch.multiple(
            market_gamble_detector,
            get_listings=mock.Mock(return_value=all_listings),
            count_listing_hashes_per_app_id=mock.Mock(return_value={"1": 1}),
            get_listings_with_other_rarity_tags=mock.Mock(return_value=({}, {})),
            enumerate_item_rarity_patterns=mock.Mock(
                return_value=rarity_patterns,
            ),
            filter_out_candidates_whose_ask_price_is_below_threshold=mock.Mock(
                return_value=badge_data,
            ),
            get_item_nameid_batch=mock.Mock(return_value={}),
            get_market_orders=mock.Mock(return_value=market_orders),
            filter_out_unmarketable_packs=mock.Mock(
                return_value=(market_orders, {}),
            ),
            sort_according_to_buzz=mock.Mock(return_value=[listing_hash]),
            print_packs_with_high_buzz=mock.Mock(),
            find_badge_arbitrages=mock.Mock(return_value={}),
            print_arbitrages=mock.Mock(),
        ):
            for look_for_profile_backgrounds in (False, True):
                result = market_gamble_detector.apply_workflow(
                    look_for_profile_backgrounds=look_for_profile_backgrounds,
                    verbose=False,
                )
                assert result is True
