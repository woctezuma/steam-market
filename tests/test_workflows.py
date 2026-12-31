import json
import re
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

import responses

import market_arbitrage_with_foil_cards
import market_buzz_detector
import market_gamble_detector


def make_unowned_listing_html(listing_hash: str, item_types: list[int]) -> str:
    actions = [
        {
            "name": "Turn into Gems...",
            "link": f"javascript:GetGooValue( '6', '123', 1, {item_type}, 1 )",
        }
        for item_type in item_types
    ]
    assets = {
        "1": {
            "6": {
                "123": {
                    "market_hash_name": listing_hash,
                    "classid": "class1",
                    "instanceid": "instance1",
                    "owner_actions": actions,
                },
            },
        },
    }
    return (
        f"<html><body><script>var g_rgAssets = {json.dumps(assets, separators=(',', ':'))}; "
        'var g_rgListingInfo = {"marketable":1}; '
        "Market_LoadOrderSpread( 123456789 );"
        "</script></body></html>"
    )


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
            find_eligible_listing_hashes=mock.Mock(return_value=[listing_hash]),
            filter_listings_with_arbitrary_price_threshold=mock.Mock(
                return_value=[listing_hash],
            ),
            filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id=mock.Mock(
                return_value=[listing_hash],
            ),
            get_item_nameid_batch=mock.Mock(return_value={}),
            load_all_listing_details=mock.Mock(return_value=listing_details),
            download_missing_goo_details=mock.Mock(return_value={"1": 100}),
            find_listing_hashes_with_unknown_item_type=mock.Mock(return_value=[]),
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

    @staticmethod
    def test_refresh_goo_data_cli_flag() -> None:
        with mock.patch.object(
            market_arbitrage_with_foil_cards,
            "apply_workflow_for_foil_cards",
        ) as apply_mock:
            assert market_arbitrage_with_foil_cards.main(["--refresh-goo-data"])

        assert apply_mock.call_args.kwargs["refresh_goo_data"] is True
        assert (
            market_arbitrage_with_foil_cards.build_argument_parser()
            .parse_args(
                [],
            )
            .refresh_goo_data
            is False
        )


class TestOfflineFoilWorkflow(unittest.TestCase):
    @staticmethod
    def run_workflow(
        html_doc: str,
        tmp_dir: str,
        *,
        expect_goo_query: bool = True,
    ) -> tuple[mock.Mock, list[str]]:
        listing_hash = "1-A (Foil)"
        listing_details_file = str(Path(tmp_dir) / "listing_details.json")
        goo_details_file = str(Path(tmp_dir) / "goo_details.json")
        Path(listing_details_file).write_text("{}", encoding="utf-8")
        Path(goo_details_file).write_text("{}", encoding="utf-8")

        with (
            mock.patch.object(
                market_arbitrage_with_foil_cards,
                "get_listings_for_foil_cards",
                return_value={listing_hash: {"sell_price": 10, "sell_listings": 1}},
            ),
            mock.patch.object(
                market_arbitrage_with_foil_cards,
                "get_listing_output_file_name_for_foil_cards",
                return_value=str(Path(tmp_dir) / "listings.json"),
            ),
            mock.patch.object(
                market_arbitrage_with_foil_cards,
                "get_listing_details_output_file_name_for_foil_cards",
                return_value=listing_details_file,
            ),
            mock.patch.object(
                market_arbitrage_with_foil_cards,
                "get_goo_details_file_name_for_foil_cards",
                return_value=goo_details_file,
            ),
            mock.patch.object(
                market_arbitrage_with_foil_cards,
                "print_arbitrages_for_foil_cards",
            ) as print_mock,
            mock.patch(
                "src.market_listing.get_rate_limits",
                return_value={"max_num_queries": 100, "cooldown": 0},
            ),
            mock.patch(
                "src.market_foil_utils.get_rate_limits",
                return_value={"max_num_queries": 100, "cooldown": 0},
            ),
            responses.RequestsMock(assert_all_requests_are_fired=True) as http_mock,
        ):
            http_mock.add(
                responses.GET,
                re.compile(r"https://steamcommunity\.com/market/listings/.*"),
                body=html_doc,
                status=200,
                content_type="text/html",
            )
            if expect_goo_query:
                http_mock.add(
                    responses.GET,
                    "https://steamcommunity.com/auction/ajaxgetgoovalueforitemtype/",
                    json={"success": 1, "goo_value": "1000"},
                    status=200,
                )
            result = market_arbitrage_with_foil_cards.apply_workflow_for_foil_cards(
                retrieve_listings_from_scratch=False,
                enforced_sack_of_gems_price=Decimal("0.40"),
                verbose=False,
            )
            request_urls = [call.request.url for call in http_mock.calls]

        assert result is True
        return print_mock, request_urls

    @staticmethod
    def test_real_workflow_validates_and_computes_unowned_listing_value() -> None:
        listing_hash = "1-A (Foil)"
        with tempfile.TemporaryDirectory() as tmp_dir:
            print_mock, request_urls = TestOfflineFoilWorkflow.run_workflow(
                make_unowned_listing_html(listing_hash, [15]),
                tmp_dir,
            )
            listing_details = json.loads(
                (Path(tmp_dir) / "listing_details.json").read_text(encoding="utf-8"),
            )
            goo_details = json.loads(
                (Path(tmp_dir) / "goo_details.json").read_text(encoding="utf-8"),
            )

        arbitrages = print_mock.call_args.args[0]
        assert set(arbitrages) == {listing_hash}
        assert arbitrages[listing_hash]["profit"] == Decimal("0.30")
        assert listing_details[listing_hash]["goo_app_id"] == "1"
        assert listing_details[listing_hash]["market_hash_name"] == listing_hash
        assert listing_details[listing_hash]["class_id"] == "class1"
        assert listing_details[listing_hash]["instance_id"] == "instance1"
        assert goo_details == {"1:15:1": 1000}

        goo_requests = [
            url for url in request_urls if "ajaxgetgoovalueforitemtype" in url
        ]
        assert len(goo_requests) == 1
        query = parse_qs(urlparse(goo_requests[0]).query)
        assert query["appid"] == ["1"]
        assert query["item_type"] == ["15"]
        assert query["border_color"] == ["1"]

    @staticmethod
    def test_real_workflow_conflicting_actions_do_not_query_or_value() -> None:
        listing_hash = "1-A (Foil)"
        with tempfile.TemporaryDirectory() as tmp_dir:
            with mock.patch(
                "src.market_foil_utils.query_goo_value",
            ) as query_mock:
                print_mock, request_urls = TestOfflineFoilWorkflow.run_workflow(
                    make_unowned_listing_html(listing_hash, [15, 16]),
                    tmp_dir,
                    expect_goo_query=False,
                )
            goo_details = json.loads(
                (Path(tmp_dir) / "goo_details.json").read_text(encoding="utf-8"),
            )

        query_mock.assert_not_called()
        assert print_mock.call_args.args[0] == {}
        assert goo_details == {}
        assert not any("ajaxgetgoovalueforitemtype" in url for url in request_urls)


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
