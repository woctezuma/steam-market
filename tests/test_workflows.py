import json
import re
import tempfile
import unittest
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, unquote, urlparse

import requests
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
            metadata_call = (
                market_arbitrage_with_foil_cards.get_item_nameid_batch.call_args.kwargs
            )
            download_call = market_arbitrage_with_foil_cards.download_missing_goo_details.call_args.kwargs
            assert metadata_call["rate_limiter"] is download_call["rate_limiter"]
            assert metadata_call["cache_ttl_seconds"] == 86400.0
            assert download_call["cache_ttl_seconds"] == 86400.0
            assert (
                metadata_call["refresh_failures"]
                is not download_call["refresh_failures"]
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

    @staticmethod
    def test_ttl_and_retry_cli_flags() -> None:
        with mock.patch.object(
            market_arbitrage_with_foil_cards,
            "apply_workflow_for_foil_cards",
        ) as apply_mock:
            assert market_arbitrage_with_foil_cards.main(
                [
                    "--goo-data-ttl-seconds",
                    "0",
                    "--max-retries",
                    "4",
                    "--retry-backoff-seconds",
                    "0.25",
                ],
            )

        kwargs = apply_mock.call_args.kwargs
        assert kwargs["goo_data_ttl_seconds"] == 0.0
        assert kwargs["max_retries"] == 4
        assert kwargs["retry_backoff_seconds"] == 0.25


class TestOfflineFoilWorkflow(unittest.TestCase):
    @staticmethod
    def run_workflow(
        html_doc: str | dict[str, str],
        tmp_dir: str,
        *,
        listings: dict[str, dict] | None = None,
        listing_details_payload: dict[str, object] | None = None,
        goo_details_payload: dict[str, object] | None = None,
        expect_goo_query: bool = True,
        refresh_goo_data: bool = False,
        goo_data_ttl_seconds: float | None = 86400.0,
        max_retries: int = 2,
        retry_backoff_seconds: float = 1.0,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        assert_all_requests: bool = True,
        listing_status: int = 200,
    ) -> tuple[mock.Mock, list[str]]:
        if listings is None:
            listings = {
                "1-A (Foil)": {"sell_price": 10, "sell_listings": 1},
            }
        listing_details_file = str(Path(tmp_dir) / "listing_details.json")
        goo_details_file = str(Path(tmp_dir) / "goo_details.json")
        Path(listing_details_file).write_text(
            json.dumps(listing_details_payload or {}),
            encoding="utf-8",
        )
        Path(goo_details_file).write_text(
            json.dumps(goo_details_payload or {}),
            encoding="utf-8",
        )

        with (
            mock.patch.object(
                market_arbitrage_with_foil_cards,
                "get_listings_for_foil_cards",
                return_value=listings,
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
            responses.RequestsMock(
                assert_all_requests_are_fired=assert_all_requests,
            ) as http_mock,
        ):
            if isinstance(html_doc, dict):

                def listing_callback(
                    request: requests.PreparedRequest,
                ) -> tuple[int, dict[str, str], str]:
                    path = unquote(urlparse(request.url).path)
                    for listing_hash, document in html_doc.items():
                        if f"/{listing_hash}/" in path:
                            return (
                                listing_status,
                                {"Content-Type": "text/html"},
                                document,
                            )
                    return 404, {}, ""

                http_mock.add_callback(
                    responses.GET,
                    re.compile(r"https://steamcommunity\.com/market/listings/.*"),
                    callback=listing_callback,
                )
            else:
                http_mock.add(
                    responses.GET,
                    re.compile(r"https://steamcommunity\.com/market/listings/.*"),
                    body=html_doc,
                    status=listing_status,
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
                refresh_goo_data=refresh_goo_data,
                goo_data_ttl_seconds=goo_data_ttl_seconds,
                max_retries=max_retries,
                retry_backoff_seconds=retry_backoff_seconds,
                clock=clock,
                sleep=sleep,
                verbose=False,
            )
            request_urls = [call.request.url for call in http_mock.calls]

        assert result is True
        return print_mock, request_urls

    @staticmethod
    def cached_payload(listing_hash: str, fetched_at: float) -> dict[str, object]:
        return {
            listing_hash: {
                "item_nameid": 123456789,
                "is_marketable": True,
                "item_type_no": 15,
                "goo_app_id": "1",
                "border_color_no": 1,
                "market_hash_name": listing_hash,
                "class_id": "class1",
                "instance_id": "instance1",
                "context_id": "6",
                "asset_id": "123",
                "fetched_at": fetched_at,
            },
        }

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
        assert goo_details["1:15:1"]["value"] == 1000
        assert goo_details["1:15:1"]["fetched_at"] >= 0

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
                "src.market_foil_utils.query_goo_value_with_retry_info",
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

    @staticmethod
    def test_real_workflow_same_app_invalid_variants_do_not_suppress_valid() -> None:
        valid_hash = "1-A"
        invalid_hash = "1-B"
        listings = {
            valid_hash: {"sell_price": 10, "sell_listings": 1},
            invalid_hash: {"sell_price": 10, "sell_listings": 1},
        }
        valid_html = make_unowned_listing_html(valid_hash, [15])
        malformed_html = make_unowned_listing_html(invalid_hash, [15]).replace(
            "GetGooValue( '6', '123', 1, 15, 1 )",
            "GetGooValue( bad )",
        )
        invalid_documents = [
            make_unowned_listing_html(invalid_hash, []),
            malformed_html,
            make_unowned_listing_html(invalid_hash, [15, 16]),
        ]

        for invalid_html in invalid_documents:
            with tempfile.TemporaryDirectory() as tmp_dir:
                print_mock, request_urls = TestOfflineFoilWorkflow.run_workflow(
                    {valid_hash: valid_html, invalid_hash: invalid_html},
                    tmp_dir,
                    listings=listings,
                )

            assert set(print_mock.call_args.args[0]) == {valid_hash}
            assert (
                len(
                    [
                        url
                        for url in request_urls
                        if "ajaxgetgoovalueforitemtype" in url
                    ],
                )
                == 1
            )

    @staticmethod
    def test_real_workflow_duplicate_keys_share_one_goo_query() -> None:
        first_hash = "1-A"
        second_hash = "1-B"
        listings = {
            first_hash: {"sell_price": 10, "sell_listings": 1},
            second_hash: {"sell_price": 10, "sell_listings": 1},
        }
        with tempfile.TemporaryDirectory() as tmp_dir:
            print_mock, request_urls = TestOfflineFoilWorkflow.run_workflow(
                {
                    first_hash: make_unowned_listing_html(first_hash, [15]),
                    second_hash: make_unowned_listing_html(second_hash, [15]),
                },
                tmp_dir,
                listings=listings,
            )
            goo_details = json.loads(
                (Path(tmp_dir) / "goo_details.json").read_text(encoding="utf-8"),
            )

        assert set(print_mock.call_args.args[0]) == {first_hash, second_hash}
        assert (
            len(
                [url for url in request_urls if "ajaxgetgoovalueforitemtype" in url],
            )
            == 1
        )
        assert goo_details["1:15:1"]["value"] == 1000

    @staticmethod
    def test_real_workflow_fresh_cache_needs_no_http() -> None:
        listing_hash = "1-A"
        with tempfile.TemporaryDirectory() as tmp_dir:
            print_mock, request_urls = TestOfflineFoilWorkflow.run_workflow(
                make_unowned_listing_html(listing_hash, [15]),
                tmp_dir,
                listings={listing_hash: {"sell_price": 10, "sell_listings": 1}},
                listing_details_payload=TestOfflineFoilWorkflow.cached_payload(
                    listing_hash,
                    1000.0,
                ),
                goo_details_payload={
                    "1:15:1": {"value": 1000, "fetched_at": 1000.0},
                },
                expect_goo_query=False,
                goo_data_ttl_seconds=100,
                clock=lambda: 1001.0,
                assert_all_requests=False,
            )

        assert set(print_mock.call_args.args[0]) == {listing_hash}
        assert not any("ajaxgetgoovalueforitemtype" in url for url in request_urls)
        assert not any("/market/listings/" in url for url in request_urls)

    @staticmethod
    def test_real_workflow_failed_refresh_preserves_disk_but_skips_valuation() -> None:
        listing_hash = "1-A"
        sleep_mock = mock.Mock()
        with tempfile.TemporaryDirectory() as tmp_dir:
            with mock.patch(
                "src.market_foil_utils.query_goo_value_with_retry_info",
                return_value=(None, 500, None),
            ) as query_mock:
                print_mock, _ = TestOfflineFoilWorkflow.run_workflow(
                    make_unowned_listing_html(listing_hash, [15]),
                    tmp_dir,
                    listings={listing_hash: {"sell_price": 10, "sell_listings": 1}},
                    listing_details_payload=TestOfflineFoilWorkflow.cached_payload(
                        listing_hash,
                        1.0,
                    ),
                    goo_details_payload={
                        "1:15:1": {"value": 1000, "fetched_at": 1.0},
                    },
                    expect_goo_query=False,
                    refresh_goo_data=True,
                    goo_data_ttl_seconds=100,
                    max_retries=1,
                    retry_backoff_seconds=0.5,
                    clock=lambda: 1000.0,
                    sleep=sleep_mock,
                )
            goo_details = json.loads(
                (Path(tmp_dir) / "goo_details.json").read_text(encoding="utf-8"),
            )

        assert print_mock.call_args.args[0] == {}
        assert query_mock.call_count == 2
        assert sleep_mock.call_args_list == [mock.call(0.5)]
        assert goo_details["1:15:1"] == {"value": 1000, "fetched_at": 1.0}

    @staticmethod
    def test_real_workflow_failed_metadata_refresh_skips_goo_query() -> None:
        listing_hash = "1-A"
        with tempfile.TemporaryDirectory() as tmp_dir:
            with mock.patch(
                "src.market_foil_utils.query_goo_value_with_retry_info",
            ) as query_mock:
                print_mock, _ = TestOfflineFoilWorkflow.run_workflow(
                    make_unowned_listing_html(listing_hash, [15]),
                    tmp_dir,
                    listings={listing_hash: {"sell_price": 10, "sell_listings": 1}},
                    listing_details_payload=TestOfflineFoilWorkflow.cached_payload(
                        listing_hash,
                        1.0,
                    ),
                    goo_details_payload={
                        "1:15:1": {"value": 1000, "fetched_at": 1.0},
                    },
                    expect_goo_query=False,
                    refresh_goo_data=True,
                    max_retries=0,
                    listing_status=500,
                )
            listing_details = json.loads(
                (Path(tmp_dir) / "listing_details.json").read_text(encoding="utf-8"),
            )
            goo_details = json.loads(
                (Path(tmp_dir) / "goo_details.json").read_text(encoding="utf-8"),
            )

        query_mock.assert_not_called()
        assert print_mock.call_args.args[0] == {}
        assert listing_details[listing_hash]["fetched_at"] == 1.0
        assert goo_details["1:15:1"] == {"value": 1000, "fetched_at": 1.0}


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
