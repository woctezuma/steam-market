import contextlib
import datetime
import inspect
import io
import json
import re
import shutil
import tempfile
import unittest
from decimal import Decimal
from http import HTTPStatus
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import requests
import responses
from requests.exceptions import ConnectionError, ReadTimeout

import market_arbitrage
import market_arbitrage_with_foil_cards
import market_buzz_detector
import market_gamble_detector
from src import (
    api_utils,
    batch_create_packs,
    creation_time_utils,
    download_steam_card_exchange,
    drop_rate_estimates,
    free_games_with_trading_cards,
    http_utils,
    inventory_utils,
    json_utils,
    list_possible_lures,
    market_arbitrage_utils,
    market_buzz_utils,
    market_foil_utils,
    market_gamble_utils,
    market_listing,
    market_order,
    market_search,
    market_utils,
    parsing_utils,
    personal_info,
    rate_limit_utils,
    sack_of_gems,
    tag_utils,
    transaction_fee,
    update_booster_game_creator,
    utils,
)
from src.exceptions import (
    MaxConsecutiveFailuresError,
    MissingCookieError,
    MissingDataError,
    RateLimitError,
    UnexpectedResponseError,
)

REPO_ROOT = Path(__file__).resolve().parent

MOCK_LISTING_HTML = """<html><body>
<script>
var g_rgAssets = {"753":{"6":{"123":{"owner_actions":[{"link":"javascript:GetGooValue( '6', '123', 753, 3, 1 )","name":"Turn into Gems..."}]}}}};
var g_rgListingInfo = {"marketable":1};
Market_LoadOrderSpread( 123456789 );
</script>
</body></html>
"""

MOCK_ORDERBOOK_DATA = {
    "data": {
        "success": True,
        "data": {
            "amtMaxBuyOrder": 20,
            "amtMinSellOrder": 25,
            "eCurrency": 3,
            "cBuyOrders": 100,
            "cSellOrders": 10,
            "rgCompactBuyOrders": [20, 100],
            "rgCompactSellOrders": [25, 10],
        },
    },
}

MOCK_ORDERBOOK_ETAG = '"mock-etag-v1"'

MOCK_ACTIONS_SEARCH_DATA = {
    "data": {
        "total_count": 1,
        "results": [
            {
                "asset_description": {"market_hash_name": "290970-1849 Booster Pack"},
                "cBuyOrders": 100,
                "cSellOrders": 1,
                "eCurrency": 3,
                "strMinSellSubtotal": "0,98€",
            },
        ],
    },
}


def orderbook_callback(request: requests.PreparedRequest) -> tuple[int, dict, str]:
    # Mimic ETag conditional caching: 304 Not Modified when If-None-Match matches.
    if request.headers.get("If-None-Match") == MOCK_ORDERBOOK_ETAG:
        return (304, {"ETag": MOCK_ORDERBOOK_ETAG}, "")
    return (
        200,
        {"ETag": MOCK_ORDERBOOK_ETAG, "Content-Type": "application/json"},
        json.dumps(MOCK_ORDERBOOK_DATA),
    )


_LISTING_QUERY_DATA = {
    "queries": [
        {
            "queryKey": ["market", "listing", 753, "290970-1849 Booster Pack"],
            "state": {
                "data": {
                    "item_nameid": 999888777,
                    "marketable": 1,
                    "assets": {
                        "753": {
                            "6": {
                                "123": {
                                    "owner_actions": [
                                        {
                                            "link": "javascript:GetGooValue( '6', '123', 753, 5, 1 )",
                                            "name": "Turn into Gems...",
                                        },
                                    ],
                                },
                            },
                        },
                    },
                },
            },
        },
    ],
}

MOCK_LISTING_HTML_SSR = (
    "<html><body><script>window.SSR.renderContext = "
    + json.dumps({"queryData": json.dumps(_LISTING_QUERY_DATA)})
    + ";</script></body></html>"
)

_SEARCH_QUERY_DATA = {
    "queries": [
        {
            "queryKey": ["market", "search"],
            "state": {
                "data": {
                    "total_count": 1,
                    "results": [
                        {
                            "hash_name": "290970-1849 Booster Pack",
                            "sell_listings": 1,
                            "sell_price": 98,
                            "sell_price_text": "0,98€",
                        },
                    ],
                },
            },
        },
    ],
}

MOCK_SEARCH_PAGE_HTML = (
    "<html><body><script>window.SSR.renderContext = "
    + json.dumps({"queryData": json.dumps(_SEARCH_QUERY_DATA)})
    + ";</script></body></html>"
)

DUMMY_COOKIE = {
    "browserid": "dummy_browserid",
    "sessionid": "dummy_sessionid",
    "steamDidLoginRefresh": "dummy_steamDidLoginRefresh",
    "steamLoginSecure": "dummy_steamLoginSecure",
}

TEST_STATE: dict[str, str] = {}

requests_mock = responses.RequestsMock(assert_all_requests_are_fired=False)
patchers: list[Any] = []


def setUpModule() -> None:
    # Run the whole test suite offline: mock every Steam endpoint, and redirect
    # data files (including the cookie file) to a temporary copy of data/.
    tmp_dir = tempfile.mkdtemp(prefix="steam-market-tests-")
    TEST_STATE["tmp_dir"] = tmp_dir

    data_dir = str(Path(tmp_dir) / "data") + "/"
    shutil.copytree(REPO_ROOT / "data", Path(tmp_dir) / "data")

    cookie_file = Path(tmp_dir) / "personal_info.json"
    cookie_file.write_text(json.dumps(DUMMY_COOKIE), encoding="utf8")

    requests_mock.start()
    requests_mock.add(
        responses.GET,
        re.compile(r"https://steamcommunity\.com/market/listings/\d+/.*"),
        body=MOCK_LISTING_HTML,
        status=200,
        content_type="text/html",
    )
    requests_mock.add_callback(
        responses.GET,
        "https://steamcommunity.com/market/orderbook",
        callback=orderbook_callback,
    )
    # /market/search/render is dead (404) since the 2026 redesign; /market/actions?q=Search is the fallback.
    requests_mock.add(
        responses.GET,
        "https://steamcommunity.com/market/search/render/",
        status=404,
    )
    requests_mock.add(
        responses.GET,
        "https://steamcommunity.com/market/actions",
        json=MOCK_ACTIONS_SEARCH_DATA,
        status=200,
    )
    requests_mock.add(
        responses.GET,
        "https://steamcommunity.com/market/search/",
        body=MOCK_SEARCH_PAGE_HTML,
        status=200,
        content_type="text/html",
    )
    requests_mock.add(responses.GET, "https://steamcommunity.com/", status=200)

    patchers.extend(
        mock.patch(target, return_value=data_dir)
        for target in (
            "src.utils.get_data_folder",
            "src.inventory_utils.get_data_folder",
        )
    )
    patchers.append(
        mock.patch(
            "src.personal_info.get_steam_cookie_file_name",
            return_value=str(cookie_file),
        ),
    )
    patchers.append(mock.patch("time.sleep"))

    for patcher in patchers:
        patcher.start()


def tearDownModule() -> None:
    for patcher in patchers:
        patcher.stop()
    patchers.clear()

    requests_mock.stop()
    requests_mock.reset()

    shutil.rmtree(TEST_STATE["tmp_dir"], ignore_errors=True)


class TestMarketListingMethods(unittest.TestCase):
    @staticmethod
    def test_get_listing_details_batch() -> None:
        listing_hashes = [
            "407420-Gabe Newell Simulator Booster Pack",
            "443380-Tokyo Babel Booster Pack",
            "15700-Oddworld: Abe's Oddysee Booster Pack",
        ]

        all_listing_details = market_listing.get_listing_details_batch(
            listing_hashes,
            save_to_disk=False,
        )

        assert len(all_listing_details) == len(listing_hashes)

    @staticmethod
    def test_main() -> None:
        assert market_listing.main() is True

    @staticmethod
    def test_parse_item_name_id() -> None:
        item_nameid, is_marketable, item_type_no = market_listing.parse_item_name_id(
            MOCK_LISTING_HTML,
        )

        assert item_nameid == 123456789
        assert is_marketable is True
        assert item_type_no == 3

    @staticmethod
    def test_parse_item_name_id_from_ssr_query_data() -> None:
        # Redesigned listing pages embed the data in window.SSR.renderContext.queryData.
        item_nameid, is_marketable, item_type_no = market_listing.parse_item_name_id(
            MOCK_LISTING_HTML_SSR,
        )

        assert item_nameid == 999888777
        assert is_marketable is True
        assert item_type_no == 5


class TestParsingUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert parsing_utils.main() is True

    @staticmethod
    def test_parse_javascript_one_liner() -> None:
        badges_as_str = '[{"appid":123,"name":"Test Game","series":1,"price":"400"}]'

        badge_creation_details = parsing_utils.parse_javascript_one_liner(badges_as_str)

        assert badge_creation_details == {
            "123": {"name": "Test Game", "gem_value": 400}
        }

    @staticmethod
    def test_parse_javascript_one_liner_with_unavailable_pack() -> None:
        badges_as_str = '[{"appid":996580,"name":"Spyro","series":1,"price":"400","unavailable":true,"available_at_time":"4 Sep @ 7:06pm"}]'

        badge_creation_details = parsing_utils.parse_javascript_one_liner(badges_as_str)

        assert (
            badge_creation_details["996580"]["next_creation_time"] == "4 Sep @ 7:06pm"
        )

    @staticmethod
    def test_parse_augmented_steam_drop_down_menu() -> None:
        lines = [
            '<option value="33680" class="available">Eversion - 1000 Gems</option>'
        ]

        badge_creation_details = parsing_utils.parse_augmented_steam_drop_down_menu(
            lines,
        )

        assert badge_creation_details == {
            "33680": {"name": "Eversion", "gem_value": 1000}
        }


class TestCreationTimeUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert creation_time_utils.main() is True

    @staticmethod
    def test_determine_whether_a_booster_pack_can_be_crafted() -> None:
        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": None},
            )
            is True
        )

        two_days_ago = creation_time_utils.get_formatted_current_time(delay_in_days=-2)
        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": two_days_ago},
            )
            is True
        )


class TestSackOfGemsMethods(unittest.TestCase):
    @staticmethod
    def test_download_sack_of_gems_price() -> None:
        sack_of_gems_price = sack_of_gems.download_sack_of_gems_price()

        assert sack_of_gems_price > 0

    @staticmethod
    def test_load_sack_of_gems_price() -> None:
        sack_of_gems_price = sack_of_gems.load_sack_of_gems_price()

        assert sack_of_gems_price > 0


class TestMarketSearchMethods(unittest.TestCase):
    @staticmethod
    def test_download_all_listings() -> None:
        assert market_search.download_all_listings() is True

    @staticmethod
    def test_get_all_listings_via_market_actions_fallback() -> None:
        # /market/search/render answers 404 in the mock, so /market/actions?q=Search is used.
        all_listings = market_search.get_all_listings()

        assert "290970-1849 Booster Pack" in all_listings
        assert all_listings["290970-1849 Booster Pack"]["sell_price"] == 98

    @staticmethod
    def test_parse_price_text_to_cents() -> None:
        assert market_search.parse_price_text_to_cents("0,98€") == 98
        assert market_search.parse_price_text_to_cents("$2.69") == 269
        assert market_search.parse_price_text_to_cents("1,000.00€") == 100000
        assert market_search.parse_price_text_to_cents("5€") == 500
        assert market_search.parse_price_text_to_cents(None) == -1
        assert market_search.parse_price_text_to_cents("") == -1

    @staticmethod
    def test_parse_price_text_to_cents_with_thousands_separators() -> None:
        # Regression test: thousands-separated prices were underestimated by 100x.
        assert market_search.parse_price_text_to_cents("1.000,00€") == 100000
        assert market_search.parse_price_text_to_cents("1,000$") == 100000
        assert market_search.parse_price_text_to_cents("1.000€") == 100000
        assert market_search.parse_price_text_to_cents("1 000,00€") == 100000
        assert market_search.parse_price_text_to_cents("1,000,000.00$") == 100000000

    @staticmethod
    def test_parse_market_action_search_results() -> None:
        result = market_search.parse_market_action_search_results(
            MOCK_ACTIONS_SEARCH_DATA,
        )

        assert result["total_count"] == 1
        assert result["results"][0]["hash_name"] == "290970-1849 Booster Pack"
        assert result["results"][0]["sell_price"] == 98
        assert result["results"][0]["sell_price_text"] == "0,98€"

    @staticmethod
    def test_parse_search_results_from_html() -> None:
        # Last-resort fallback: results embedded in the search page's SSR query cache.
        total_count, results = market_search.parse_search_results_from_html(
            MOCK_SEARCH_PAGE_HTML,
        )

        assert total_count == 1
        assert results[0]["hash_name"] == "290970-1849 Booster Pack"

    @staticmethod
    def test_parse_search_results_from_html_normalizes_missing_keys() -> None:
        # Regression test: raw SSR entries may lack the normalized keys.
        ssr_data = {
            "queries": [
                {
                    "state": {
                        "data": {
                            "total_count": 1,
                            "results": [{"hash_name": "290970-1849 Booster Pack"}],
                        },
                    },
                },
            ],
        }
        html_doc = (
            "<html><body><script>window.SSR.renderContext = "
            + json.dumps({"queryData": json.dumps(ssr_data)})
            + ";</script></body></html>"
        )

        total_count, results = market_search.parse_search_results_from_html(html_doc)

        assert total_count == 1
        assert results[0]["hash_name"] == "290970-1849 Booster Pack"
        assert results[0]["sell_listings"] is None
        assert results[0]["sell_price"] == -1
        assert results[0]["sell_price_text"] is None

    @staticmethod
    def test_get_all_listings_via_ssr_fallback_with_missing_keys() -> None:
        # Regression test: the SSR fallback crashed with KeyError on raw entries.
        ssr_data = {
            "queries": [
                {
                    "state": {
                        "data": {
                            "total_count": 1,
                            "results": [{"hash_name": "290970-1849 Booster Pack"}],
                        },
                    },
                },
            ],
        }
        html_doc = (
            "<html><body><script>window.SSR.renderContext = "
            + json.dumps({"queryData": json.dumps(ssr_data)})
            + ";</script></body></html>"
        )

        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/market/search/render/",
                status=404,
            )
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/market/actions",
                status=404,
            )
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/market/search/",
                body=html_doc,
                status=200,
                content_type="text/html",
            )

            all_listings = market_search.get_all_listings()

        assert "290970-1849 Booster Pack" in all_listings
        assert all_listings["290970-1849 Booster Pack"]["sell_price"] == -1

    @staticmethod
    def test_get_all_listings_aborts_after_consecutive_failures() -> None:
        # Regression test: persistent connection errors caused an infinite loop.
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            for url in (
                "https://steamcommunity.com/market/search/render/",
                "https://steamcommunity.com/market/actions",
                "https://steamcommunity.com/market/search/",
            ):
                local_mock.add(responses.GET, url, body=ConnectionError())

            with pytest.raises(MaxConsecutiveFailuresError):
                market_search.get_all_listings()


class TestMarketUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_load_aggregated_badge_data() -> None:
        aggregated_badge_data = market_utils.load_aggregated_badge_data()

        assert aggregated_badge_data


class TestCommandLineDefaults(unittest.TestCase):
    @staticmethod
    def test_function_and_cli_defaults_match() -> None:
        workflows = (
            (market_arbitrage, market_arbitrage.apply_workflow),
            (
                market_arbitrage_with_foil_cards,
                market_arbitrage_with_foil_cards.apply_workflow_for_foil_cards,
            ),
            (market_buzz_detector, market_buzz_detector.apply_workflow),
            (market_gamble_detector, market_gamble_detector.apply_workflow),
        )

        for module, function in workflows:
            signature = inspect.signature(function)
            cli_defaults = vars(module.build_argument_parser().parse_args([]))
            for name, value in cli_defaults.items():
                assert signature.parameters[name].default == value, (
                    f"{module.__name__}.{name}"
                )

    @staticmethod
    def test_main_uses_argument_parser() -> None:
        workflows = (
            (market_arbitrage, "apply_workflow"),
            (market_arbitrage_with_foil_cards, "apply_workflow_for_foil_cards"),
            (market_buzz_detector, "apply_workflow"),
            (market_gamble_detector, "apply_workflow"),
        )

        for module, function_name in workflows:
            with mock.patch.object(
                module,
                function_name,
                return_value=True,
            ) as apply_mock:
                module.main([])

            apply_mock.assert_called_once()


class TestMarketArbitrageMethods(unittest.TestCase):
    @staticmethod
    def test_apply_workflow() -> None:
        flag = market_arbitrage.apply_workflow(
            retrieve_listings_from_scratch=False,
            retrieve_market_orders_online=False,
        )

        assert flag

    @staticmethod
    def test_apply_workflow_preserves_offline_mode() -> None:
        with (
            mock.patch(
                "market_arbitrage.get_filtered_badge_data",
                return_value={},
            ),
            mock.patch(
                "market_arbitrage.load_market_order_data",
                return_value={},
            ) as load_mock,
            mock.patch("market_arbitrage.find_badge_arbitrages", return_value={}),
            mock.patch("market_arbitrage.print_gem_price_reminder"),
            mock.patch("market_arbitrage.print_arbitrages"),
            mock.patch(
                "market_arbitrage.update_badge_arbitrages_with_latest_market_order_data",
                return_value={},
            ) as update_mock,
        ):
            market_arbitrage.apply_workflow(
                retrieve_listings_from_scratch=False,
                retrieve_market_orders_online=False,
            )

        assert load_mock.call_args.kwargs["retrieve_market_orders_online"] is False
        assert update_mock.call_args.kwargs["retrieve_market_orders_online"] is False

    @staticmethod
    def test_apply_workflow_with_marketability_update_and_transactions() -> None:
        listing_hash = "1-A Booster Pack"
        badge_data = {"1": {"listing_hash": listing_hash}}
        latest_arbitrages = {listing_hash: {"is_marketable": True}}
        prices = {listing_hash: 23}

        with (
            mock.patch(
                "market_arbitrage.get_filtered_badge_data",
                return_value=badge_data,
            ),
            mock.patch("market_arbitrage.load_market_order_data", return_value={}),
            mock.patch("market_arbitrage.find_badge_arbitrages", return_value={}),
            mock.patch("market_arbitrage.print_gem_price_reminder"),
            mock.patch("market_arbitrage.print_arbitrages"),
            mock.patch(
                "market_arbitrage.update_badge_arbitrages_with_latest_market_order_data",
                return_value=latest_arbitrages,
            ),
            mock.patch(
                "market_arbitrage.update_marketability_status",
                return_value={listing_hash: {"is_marketable": True}},
            ),
            mock.patch(
                "market_arbitrage.convert_arbitrages_for_batch_create_then_sell",
                return_value=prices,
            ),
            mock.patch(
                "market_arbitrage.create_then_sell_booster_packs_for_batch",
                return_value=({}, {}),
            ) as create_mock,
        ):
            result = market_arbitrage.apply_workflow(
                retrieve_listings_from_scratch=False,
                retrieve_market_orders_online=False,
                automatically_create_then_sell_booster_packs=True,
                enforce_update_of_marketability_status=True,
                profile_id="profile",
            )

        assert result is True
        create_mock.assert_called_once_with(
            prices,
            focus_on_marketable_items=True,
            profile_id="profile",
        )


class TestMarketOrderMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert market_order.main() is True

    @staticmethod
    def test_download_market_order_data_via_orderbook() -> None:
        bid_price, ask_price, bid_volume, ask_volume, etag = (
            market_order.download_market_order_data("290970-1849 Booster Pack")
        )

        # Amounts are integer cents in the mock: bid 20 -> 0.20 EUR, ask 25 -> 0.25 EUR
        assert (bid_price, ask_price, bid_volume, ask_volume) == (
            Decimal("0.2"),
            Decimal("0.25"),
            100,
            10,
        )
        assert etag == MOCK_ORDERBOOK_ETAG

    @staticmethod
    def test_download_market_order_data_etag_caching() -> None:
        listing_hash = "290970-1849 Booster Pack"

        bid_price, ask_price, bid_volume, ask_volume, etag = (
            market_order.download_market_order_data(listing_hash)
        )
        assert etag == MOCK_ORDERBOOK_ETAG

        previous_market_order_data = {
            "bid": bid_price,
            "ask": ask_price,
            "bid_volume": bid_volume,
            "ask_volume": ask_volume,
            "etag": etag,
        }

        # Second call sends If-None-Match and gets 304: cached values are returned.
        result = market_order.download_market_order_data(
            listing_hash,
            previous_market_order_data=previous_market_order_data,
        )

        assert result == (bid_price, ask_price, bid_volume, ask_volume, etag)
        assert (
            requests_mock.calls[-1].request.headers["If-None-Match"]
            == MOCK_ORDERBOOK_ETAG
        )


class TestUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert utils.main() is True

    @staticmethod
    def test_convert_listing_hash() -> None:
        listing_hash = "290970-1849 Booster Pack"

        assert utils.convert_listing_hash_to_app_id(listing_hash) == "290970"
        assert utils.convert_listing_hash_to_app_name(listing_hash) == "1849"
        assert utils.convert_to_listing_hash("290970", "1849") == listing_hash

    @staticmethod
    def test_convert_listing_hash_to_app_name_edge_cases() -> None:
        # Dashes inside the app name are preserved.
        assert (
            utils.convert_listing_hash_to_app_name("290970-My-Game Booster Pack")
            == "My-Game"
        )
        # The suffix is only stripped when present (previously 13 chars were
        # chopped unconditionally).
        assert utils.convert_listing_hash_to_app_name("290970-1849") == "1849"
        # A listing hash without any dash is rejected with a clear error
        # (previously an IndexError).
        with pytest.raises(ValueError, match="Invalid listing hash"):
            utils.convert_listing_hash_to_app_name("nodash")


class TestTransactionFeeMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert transaction_fee.main() is True

    @staticmethod
    def test_compute_sell_price_without_fee_small_prices() -> None:
        expected = {
            Decimal("0.03"): Decimal("0.01"),
            Decimal("0.10"): Decimal("0.08"),
            Decimal("0.21"): Decimal("0.19"),
            Decimal("0.30"): Decimal("0.27"),
            Decimal("0.44"): Decimal("0.39"),
            Decimal("0.66"): Decimal("0.59"),
        }

        for price_including_fee, price_without_fee in expected.items():
            assert (
                transaction_fee.compute_sell_price_without_fee(price_including_fee)
                == price_without_fee
            )
            assert transaction_fee.compute_sell_price_without_fee(
                price_including_fee
            ) == transaction_fee.get_ground_truth_sell_price_without_fee(
                price_including_fee,
            )

    @staticmethod
    def test_compute_sell_price_without_fee_larger_prices() -> None:
        assert transaction_fee.compute_sell_price_without_fee(
            Decimal("1.00")
        ) == Decimal(
            "0.87",
        )
        assert transaction_fee.compute_sell_price_without_fee(
            Decimal("2.50")
        ) == Decimal(
            "2.16",
        )

    @staticmethod
    def test_compute_sell_price_without_fee_accepts_int_and_float() -> None:
        # JSON sentinels may be ints and API responses floats: both are normalized.
        assert transaction_fee.compute_sell_price_without_fee(1) == Decimal("0.87")
        assert transaction_fee.compute_sell_price_without_fee(2.5) == Decimal("2.16")
        assert transaction_fee.to_cents(-1) == -100

    @staticmethod
    def test_ground_truth_fee_rejects_large_prices() -> None:
        with pytest.raises(ValueError, match=re.escape("0.66")):
            transaction_fee.get_ground_truth_sell_price_without_fee(Decimal("1.00"))


class TestPersonalInfoMethods(unittest.TestCase):
    @staticmethod
    def test_cookie_values_are_never_printed() -> None:
        # Regression test: cookie values are session credentials and must stay secret.
        secret_cookie = {
            "steamLoginSecure": "secret-session-value",
            "sessionid": "secret-session-id",
        }

        buffer = io.StringIO()
        with (
            mock.patch(
                "src.personal_info.load_steam_cookie_from_disk",
                return_value=secret_cookie,
            ),
            contextlib.redirect_stdout(buffer),
        ):
            personal_info.get_cookie_dict(verbose=True)
            personal_info.update_cookie_dict(
                dict(secret_cookie),
                {"sessionid": "new-secret-value"},
                verbose=True,
            )

        output = buffer.getvalue()
        assert "secret-session-value" not in output
        assert "secret-session-id" not in output
        assert "new-secret-value" not in output


class TestBatchCreatePacksMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert batch_create_packs.main(is_a_simulation=True) is True

    @staticmethod
    def test_cli_is_dry_run_by_default() -> None:
        with mock.patch(
            "src.batch_create_packs.main",
            return_value=True,
        ) as main_mock:
            assert batch_create_packs.cli([]) is True

        main_mock.assert_called_once_with(
            retrieve_listings_from_scratch=False,
            is_a_simulation=True,
            is_marketable=True,
        )


class TestDropRateEstimatesMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert drop_rate_estimates.main() is True


class TestUpdateBoosterGameCreatorMethods(unittest.TestCase):
    @staticmethod
    def test_extract_booster_packs_javascript_same_line() -> None:
        html_doc = (
            "<html><body><script>CBoosterCreatorPage.Init( "
            '[{"appid":220,"name":"Half-Life 2","series":1,"price":"750"}]'
            " );</script></body></html>"
        )

        badges_as_str = update_booster_game_creator.extract_booster_packs_javascript(
            html_doc,
        )

        assert json.loads(badges_as_str) == [
            {"appid": 220, "name": "Half-Life 2", "series": 1, "price": "750"},
        ]

    @staticmethod
    def test_extract_booster_packs_javascript_next_line() -> None:
        html_doc = (
            "<script>CBoosterCreatorPage.Init(\n"
            '[{"appid":996580,"name":"Spyro","series":1,"price":"400",'
            '"unavailable":true,"available_at_time":"4 Sep @ 7:06pm"}]\n'
            ", {});</script>"
        )

        badges = json.loads(
            update_booster_game_creator.extract_booster_packs_javascript(html_doc),
        )

        assert badges[0]["unavailable"] is True
        assert badges[0]["available_at_time"] == "4 Sep @ 7:06pm"

    @staticmethod
    def test_extract_booster_packs_javascript_missing_marker() -> None:
        with pytest.raises(ValueError, match=re.escape("CBoosterCreatorPage.Init")):
            update_booster_game_creator.extract_booster_packs_javascript(
                "<html></html>",
            )

    @staticmethod
    def test_extract_booster_packs_javascript_missing_array() -> None:
        with pytest.raises(ValueError, match="booster pack list"):
            update_booster_game_creator.extract_booster_packs_javascript(
                "<script>CBoosterCreatorPage.Init();</script>",
            )

    @staticmethod
    def test_update_file_preserves_header_and_roundtrips() -> None:
        html_doc = (
            "<script>CBoosterCreatorPage.Init( "
            '[{"appid":220,"name":"Half-Life 2","series":1,"price":"750"},'
            '{"appid":996580,"name":"Spyro","series":1,"price":"400",'
            '"unavailable":true,"available_at_time":"4 Sep @ 7:06pm"}]'
            " );</script>"
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "booster_game_creator_from_javascript.txt")
            Path(file_name).write_text(
                "# Account: https://steamcommunity.com/profiles/123\n"
                "# Reference: old\n"
                "old data\n",
                encoding="utf-8",
            )

            num_packs = update_booster_game_creator.update_booster_game_creator_file(
                html_doc,
                file_name,
            )

            assert num_packs == 2

            lines = Path(file_name).read_text(encoding="utf-8").splitlines()
            assert lines[0] == "# Account: https://steamcommunity.com/profiles/123"
            assert lines[1] == "# Reference: old"

            badge_creation_details = parsing_utils.parse_badge_creation_details(
                file_name,
            )

        assert badge_creation_details["220"] == {
            "name": "Half-Life 2",
            "gem_value": 750,
        }
        assert (
            badge_creation_details["996580"]["next_creation_time"] == "4 Sep @ 7:06pm"
        )

    @staticmethod
    def test_update_file_default_header() -> None:
        html_doc = (
            "<script>CBoosterCreatorPage.Init( "
            '[{"appid":220,"name":"Half-Life 2","series":1,"price":"750"}]'
            " );</script>"
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "new_file.txt")

            update_booster_game_creator.update_booster_game_creator_file(
                html_doc,
                file_name,
            )

            first_line = Path(file_name).read_text(encoding="utf-8").splitlines()[0]

        assert (
            first_line
            == "# Reference: https://steamcommunity.com/tradingcards/boostercreator/"
        )

    @staticmethod
    def test_download_booster_creator_page() -> None:
        html_doc = "<html><body>Booster Creator</body></html>"

        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                update_booster_game_creator.get_booster_creator_url(),
                body=html_doc,
                status=200,
            )

            assert (
                update_booster_game_creator.download_booster_creator_page() == html_doc
            )

    @staticmethod
    def test_main() -> None:
        html_doc = (
            "<script>CBoosterCreatorPage.Init( "
            '[{"appid":220,"name":"Half-Life 2","series":1,"price":"750"}]'
            " );</script>"
        )

        with mock.patch(
            "src.update_booster_game_creator.download_booster_creator_page",
            return_value=html_doc,
        ):
            assert update_booster_game_creator.main() is True


class TestDownloadSteamCardExchangeMethods(unittest.TestCase):
    @staticmethod
    def test_compute_gem_amount_required_to_craft_booster_pack() -> None:
        assert (
            download_steam_card_exchange.compute_gem_amount_required_to_craft_booster_pack(
                3,
            )
            == Decimal(2000)
        )
        assert (
            download_steam_card_exchange.compute_gem_amount_required_to_craft_booster_pack(
                6,
            )
            == Decimal(1000)
        )

    @staticmethod
    def test_parse_data_from_steam_card_exchange() -> None:
        response = {
            "data": [
                [[220, "Half-Life 2"], 3],
                [[440, "Team Fortress 2"], 0],
            ],
        }

        dico = download_steam_card_exchange.parse_data_from_steam_card_exchange(
            response,
        )

        dico_with_str_keys = {str(app_id): data for app_id, data in dico.items()}

        assert set(dico_with_str_keys) == {"220"}
        assert dico_with_str_keys["220"]["name"] == "Half-Life 2"
        assert dico_with_str_keys["220"]["num_cards_per_set"] == 3
        assert dico_with_str_keys["220"]["gem_amount"] == Decimal(2000)

    @staticmethod
    def test_parse_data_from_steam_card_exchange_empty_response() -> None:
        assert (
            download_steam_card_exchange.parse_data_from_steam_card_exchange({}) == {}
        )

    @staticmethod
    def test_parse_data_from_steam_card_exchange_loads_from_disk() -> None:
        dico = download_steam_card_exchange.parse_data_from_steam_card_exchange()

        assert dico

    @staticmethod
    def test_save_and_load_data_roundtrip() -> None:
        response = {"data": [[[220, "Half-Life 2"], 3]]}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "steam_card_exchange.json")

            download_steam_card_exchange.save_data_from_steam_card_exchange(
                response,
                file_name,
            )

            assert (
                download_steam_card_exchange.load_data_from_steam_card_exchange(
                    file_name,
                )
                == response
            )

    @staticmethod
    def test_download_data_from_steam_card_exchange() -> None:
        response = {"data": [[[220, "Half-Life 2"], 3]]}

        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                download_steam_card_exchange.get_steamcardexchange_api_end_point_url(),
                json=response,
                status=200,
            )

            with tempfile.TemporaryDirectory() as tmp_dir:
                file_name = str(Path(tmp_dir) / "steam_card_exchange.json")

                result = (
                    download_steam_card_exchange.download_data_from_steam_card_exchange(
                        file_name,
                    )
                )

                assert result == response
                assert Path(file_name).exists()

    @staticmethod
    def test_download_data_from_steam_card_exchange_http_error() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                download_steam_card_exchange.get_steamcardexchange_api_end_point_url(),
                status=500,
            )

            result = (
                download_steam_card_exchange.download_data_from_steam_card_exchange(
                    save_to_disk=False,
                )
            )

        assert result is None

    @staticmethod
    def test_load_falls_back_to_download_when_file_is_missing() -> None:
        response = {"data": [[[220, "Half-Life 2"], 3]]}

        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                download_steam_card_exchange.get_steamcardexchange_api_end_point_url(),
                json=response,
                status=200,
            )

            with tempfile.TemporaryDirectory() as tmp_dir:
                file_name = str(Path(tmp_dir) / "missing.json")

                result = (
                    download_steam_card_exchange.load_data_from_steam_card_exchange(
                        file_name,
                    )
                )

                assert result == response
                assert Path(file_name).exists()


class TestTagUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_get_tag_drop_rate_str() -> None:
        assert tag_utils.get_tag_drop_rate_str() == "tag_droprate_0"
        assert tag_utils.get_tag_drop_rate_str(None) == "tag_droprate_0"
        assert tag_utils.get_tag_drop_rate_str("common") == "tag_droprate_0"
        assert tag_utils.get_tag_drop_rate_str("uncommon") == "tag_droprate_1"
        assert tag_utils.get_tag_drop_rate_str("rare") == "tag_droprate_2"
        assert tag_utils.get_tag_drop_rate_str("extraordinary") == "tag_droprate_3"


class TestJsonUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_save_and_load_json_roundtrip_with_decimal() -> None:
        data = {"price": Decimal("0.10"), "count": 3}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "nested" / "data.json")

            json_utils.save_json(data, file_name)

            loaded = json_utils.load_json(file_name)

        assert loaded == {"price": Decimal("0.1"), "count": 3}

    @staticmethod
    def test_save_json_preserves_decimal_precision() -> None:
        value = Decimal("0.123456789012345678901234567890")

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "data.json")
            json_utils.save_json({"value": value}, file_name)

            raw_content = Path(file_name).read_text(encoding="utf-8")
            loaded = json_utils.load_json(file_name)

        assert str(value) in raw_content
        assert loaded == {"value": value}

    @staticmethod
    def test_save_json_without_prettify() -> None:
        data = {"price": Decimal("0.10")}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "data.json")

            json_utils.save_json(data, file_name, prettify=False)

            raw_content = Path(file_name).read_text(encoding="utf-8")
            assert "\n" not in raw_content

            assert json_utils.load_json(file_name) == {"price": Decimal("0.1")}

    @staticmethod
    def test_save_json_rejects_unserializable_values() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "data.json")
            Path(file_name).write_text("original", encoding="utf-8")

            with pytest.raises(TypeError, match="not JSON serializable"):
                json_utils.save_json({"bad": {1, 2}}, file_name)

            assert Path(file_name).read_text(encoding="utf-8") == "original"
            assert list(Path(tmp_dir).iterdir()) == [Path(file_name)]


class TestCreationTimeUtilsParsingMethods(unittest.TestCase):
    @staticmethod
    def test_get_time_struct_from_str() -> None:
        time_struct = creation_time_utils.get_time_struct_from_str("14 Sep @ 10:48pm")

        assert (
            time_struct.month,
            time_struct.day,
            time_struct.hour,
            time_struct.minute,
        ) == (9, 14, 22, 48)

    @staticmethod
    def test_get_time_struct_from_str_with_current_year() -> None:
        time_struct = creation_time_utils.get_time_struct_from_str(
            "14 Sep @ 10:48pm",
            use_current_year=True,
        )

        assert time_struct.year == creation_time_utils.get_current_time().year

    @staticmethod
    def test_prepend_year_to_time_as_str() -> None:
        assert (
            creation_time_utils.prepend_year_to_time_as_str(
                "14 Sep @ 10:48pm",
                year_to_prepend=2026,
            )
            == "2026 14 Sep @ 10:48pm"
        )

    @staticmethod
    def test_cooldown_durations() -> None:
        assert creation_time_utils.get_crafting_cooldown_duration_in_days() == 1
        assert creation_time_utils.get_crafting_cooldown_duration_in_seconds() == 86400

    @staticmethod
    def test_load_next_creation_time_data_missing_file() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing_file = str(Path(tmp_dir) / "missing.json")

            assert creation_time_utils.load_next_creation_time_data(missing_file) == {}

    @staticmethod
    def test_determine_whether_a_booster_pack_can_be_crafted_within_cooldown() -> None:
        current_time = datetime.datetime(2026, 6, 1, 12, 0, tzinfo=datetime.UTC)

        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": "01 Jun @ 11:00am"},
                current_time,
            )
            is True
        )
        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": "01 Jun @ 01:00pm"},
                current_time,
            )
            is False
        )

    @staticmethod
    def test_determine_whether_a_booster_pack_can_be_crafted_at_exact_time() -> None:
        current_time = datetime.datetime(2026, 6, 1, 12, 0, tzinfo=datetime.UTC)

        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": "01 Jun @ 12:00pm"},
                current_time,
            )
            is True
        )

    @staticmethod
    def test_determine_whether_a_booster_pack_can_be_crafted_new_year_edge() -> None:
        current_time = datetime.datetime(2026, 12, 31, 23, 0, tzinfo=datetime.UTC)

        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": "01 Jan @ 12:00am"},
                current_time,
            )
            is False
        )


class TestUtilsHelpersMethods(unittest.TestCase):
    @staticmethod
    def test_parse_ssr_query_data() -> None:
        payload = {"queries": [{"queryKey": ["market", "listing"]}]}
        inner_json = json.dumps(payload)

        for separator in (":", "="):
            html_doc = (
                f'<script>window.SSR.renderContext = {{"queryData" {separator} '
                f"{json.dumps(inner_json)}}}</script>"
            )

            assert utils.parse_ssr_query_data(html_doc) == payload

    @staticmethod
    def test_parse_ssr_query_data_invalid_or_missing() -> None:
        assert utils.parse_ssr_query_data("<html></html>") is None
        assert (
            utils.parse_ssr_query_data('<script>"queryData": "not json"</script>')
            is None
        )

    @staticmethod
    def test_iter_json_values() -> None:
        node = [1, [2]]

        assert list(utils.iter_json_values(node)) == [node, 1, [2], 2]

    @staticmethod
    def test_find_first_value_for_key() -> None:
        node = {"a": [{"b": 1}, "hello world"], "c": {"b": 2}}

        assert utils.find_first_value_for_key(node, "b") == 1
        assert utils.find_first_value_for_key(node, "missing") is None

    @staticmethod
    def test_find_first_string_containing() -> None:
        node = {"a": [{"b": 1}, "hello world"], "c": {"b": 2}}

        assert utils.find_first_string_containing(node, "world") == "hello world"
        assert utils.find_first_string_containing(node, "absent") is None

    @staticmethod
    def test_get_cushioned_cooldown_in_seconds() -> None:
        assert utils.get_cushioned_cooldown_in_seconds(5) == 310
        assert utils.get_cushioned_cooldown_in_seconds(0) == 10

    @staticmethod
    def test_file_name_helpers() -> None:
        assert utils.get_badge_creation_file_name().endswith(
            "booster_game_creator.txt",
        )
        assert utils.get_badge_creation_file_name(from_javascript=True).endswith(
            "booster_game_creator_from_javascript.txt",
        )
        assert utils.get_steam_card_exchange_file_name().endswith(
            "steam_card_exchange.json",
        )
        assert utils.get_next_creation_time_file_name().endswith(
            "next_creation_times.json",
        )
        assert utils.get_listing_output_file_name().endswith("listings.json")
        assert utils.get_listing_output_file_name_for_foil_cards().endswith(
            "listings_for_foil_cards.json",
        )
        assert utils.get_goo_details_file_name_for_foil_cards().endswith(
            "goo_details_for_foil_cards.json",
        )
        assert utils.get_sack_of_gems_listing_file_name().endswith(
            "listing_sack_of_gems.json",
        )
        assert utils.get_market_order_file_name().endswith("market_orders.json")

    @staticmethod
    def test_get_listing_output_file_name_suffix() -> None:
        assert utils.get_listing_output_file_name_suffix(rarity="common") == ""
        assert (
            utils.get_listing_output_file_name_suffix(rarity="uncommon")
            == "_rarity_tag_droprate_1"
        )
        assert (
            utils.get_listing_output_file_name_suffix(
                tag_drop_rate_str="tag_droprate_2",
            )
            == "_rarity_tag_droprate_2"
        )
        assert utils.get_listing_output_file_name_for_emoticons(
            rarity="rare",
        ).endswith("listings_for_emoticons_rarity_tag_droprate_2.json")

    @staticmethod
    def test_urls_and_category_names() -> None:
        assert (
            utils.get_steamcardexchange_url("290970")
            == "https://www.steamcardexchange.net/index.php?gamepage-appid-290970"
        )
        assert (
            utils.get_steam_store_url("290970")
            == "https://store.steampowered.com/app/290970/"
        )
        assert utils.get_category_name_for_booster_packs() == "booster packs"
        assert (
            utils.get_category_name_for_profile_backgrounds() == "profile backgrounds"
        )
        assert utils.get_category_name_for_emoticons() == "emoticons"
        assert utils.get_listing_hash_suffix() == " Booster Pack"
        assert (
            utils.convert_to_listing_hash("290970", "1849", listing_hash_suffix="")
            == "290970-1849"
        )

    @staticmethod
    def test_get_bullet_point_for_display() -> None:
        assert utils.get_bullet_point_for_display() == "*   "
        assert (
            utils.get_bullet_point_for_display(use_numbered_bullet_points=True)
            == "1.   "
        )


class TestRateLimiterMethods(unittest.TestCase):
    @staticmethod
    def test_cooldown_happens_before_the_next_query() -> None:
        events: list[object] = []
        limiter = rate_limit_utils.RateLimiter(
            {"max_num_queries": 2, "cooldown": 10},
            on_cooldown=lambda: events.append("save"),
        )

        with mock.patch(
            "src.rate_limit_utils.time.sleep",
            side_effect=lambda seconds: events.append(("sleep", seconds)),
        ):
            for _ in range(3):
                limiter.before_query()
                events.append("query")

        assert events == [
            "query",
            "query",
            "save",
            ("sleep", 10),
            "query",
        ]
        assert limiter.query_count == 1

    @staticmethod
    def test_no_cooldown_is_needed_after_the_final_query() -> None:
        limiter = rate_limit_utils.RateLimiter(
            {"max_num_queries": 1, "cooldown": 10},
        )

        with mock.patch("src.rate_limit_utils.time.sleep") as sleep_mock:
            limiter.before_query()

        sleep_mock.assert_not_called()
        assert limiter.query_count == 1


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


class TestHttpUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_update_cookie_from_response_without_response() -> None:
        cookie = {"sessionid": "abc"}

        assert http_utils.update_cookie_from_response(cookie, None) is cookie

    @staticmethod
    def test_update_cookie_from_response_without_new_values() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(responses.GET, "https://steamcommunity.com/", status=200)

            resp_data = requests.get("https://steamcommunity.com/", timeout=5)

        cookie = {"sessionid": "abc"}

        assert http_utils.update_cookie_from_response(dict(cookie), resp_data) == cookie


class TestPersonalInfoStorageMethods(unittest.TestCase):
    @staticmethod
    def test_save_and_load_cookie_roundtrip() -> None:
        cookie = {"steamLoginSecure": "value"}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "personal_info.json")

            assert personal_info.save_steam_cookie_to_disk(cookie, file_name) is True
            assert personal_info.load_steam_cookie_from_disk(file_name) == cookie

    @staticmethod
    def test_load_cookie_missing_file() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing_file = str(Path(tmp_dir) / "missing.json")

            assert personal_info.load_steam_cookie_from_disk(missing_file) == {}

    @staticmethod
    def test_save_empty_cookie_is_skipped() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "personal_info.json")

            assert personal_info.save_steam_cookie_to_disk({}, file_name) is False
            assert not Path(file_name).exists()

    @staticmethod
    def test_update_and_save_cookie_to_disk_if_values_changed() -> None:
        cookie = {"steamLoginSecure": "old", "sessionid": "abc"}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "personal_info.json")

            updated = personal_info.update_and_save_cookie_to_disk_if_values_changed(
                dict(cookie),
                {"steamLoginSecure": "new"},
                file_name_with_personal_info=file_name,
            )

            assert updated["steamLoginSecure"] == "new"
            assert personal_info.load_steam_cookie_from_disk(file_name) == updated

            unchanged = personal_info.update_and_save_cookie_to_disk_if_values_changed(
                dict(cookie),
                {"steamLoginSecure": "old"},
                file_name_with_personal_info=file_name,
            )

            assert unchanged == cookie

    @staticmethod
    def test_update_cookie_adds_allowed_fields_only() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "personal_info.json")
            updated = personal_info.update_and_save_cookie_to_disk_if_values_changed(
                {"steamLoginSecure": "old"},
                {"sessionid": "new", "browserid": "unrelated"},
                file_name_with_personal_info=file_name,
            )

            assert updated == {
                "steamLoginSecure": "old",
                "sessionid": "new",
            }
            assert personal_info.load_steam_cookie_from_disk(file_name) == updated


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


class TestMarketFoilUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_get_border_color_no_for_trading_cards() -> None:
        assert (
            market_foil_utils.get_border_color_no_for_trading_cards(is_foil=True) == 1
        )
        assert (
            market_foil_utils.get_border_color_no_for_trading_cards(is_foil=False) == 0
        )
        assert market_foil_utils.get_border_color_no_for_trading_cards() == 0

    @staticmethod
    def test_get_item_type_no_for_trading_cards_default() -> None:
        assert market_foil_utils.get_item_type_no_for_trading_cards(verbose=False) == 2

    @staticmethod
    def test_get_steam_goo_value_parameters() -> None:
        params = market_foil_utils.get_steam_goo_value_parameters(
            "753",
            item_type=15,
            is_foil=True,
            verbose=False,
        )

        assert params == {"appid": "753", "item_type": 15, "border_color": 1}

    @staticmethod
    def test_group_listing_hashes_by_app_id() -> None:
        all_listings: dict[str, dict] = {"290970-A": {}, "290970-B": {}, "440-C": {}}

        groups = market_foil_utils.group_listing_hashes_by_app_id(
            all_listings,
            verbose=False,
        )

        assert groups == {"290970": ["290970-A", "290970-B"], "440": ["440-C"]}

    @staticmethod
    def test_find_cheapest_listing_hashes() -> None:
        all_listings = {
            "1-A": {"sell_price": 100, "sell_listings": 5},
            "1-B": {"sell_price": 100, "sell_listings": 10},
            "1-C": {"sell_price": 50, "sell_listings": 1},
            "2-D": {"sell_price": 200, "sell_listings": 3},
        }

        cheapest = market_foil_utils.find_cheapest_listing_hashes(
            all_listings,
            {"1": ["1-A", "1-B", "1-C"], "2": ["2-D"]},
        )

        assert set(cheapest) == {"1-C", "2-D"}

        cheapest = market_foil_utils.find_cheapest_listing_hashes(
            all_listings,
            {"1": ["1-A", "1-B"]},
        )

        assert cheapest == ["1-B"]

    @staticmethod
    def test_find_representative_listing_hashes() -> None:
        groups = {"1": ["1-B", "1-A"], "2": ["2-C"]}

        assert market_foil_utils.find_representative_listing_hashes(groups) == [
            "1-A",
            "2-C",
        ]
        assert market_foil_utils.find_representative_listing_hashes(
            groups,
            {"1": ["1-B"]},
        ) == ["1-B", "2-C"]

    @staticmethod
    def test_find_eligible_listing_hashes() -> None:
        all_listings = {
            "1-A": {"sell_listings": 1, "sell_price": 100},
            "1-B": {"sell_listings": 0, "sell_price": 100},
            "1-C": {"sell_listings": 1, "sell_price": 0},
        }

        assert market_foil_utils.find_eligible_listing_hashes(all_listings) == ["1-A"]

    @staticmethod
    def test_filter_listings_with_arbitrary_price_threshold() -> None:
        all_listings = {"1-A": {"sell_price": 50}, "1-B": {"sell_price": 150}}
        listing_hashes = ["1-A", "1-B"]

        assert (
            market_foil_utils.filter_listings_with_arbitrary_price_threshold(
                all_listings,
                listing_hashes,
                verbose=False,
            )
            == listing_hashes
        )
        assert market_foil_utils.filter_listings_with_arbitrary_price_threshold(
            all_listings,
            listing_hashes,
            Decimal(100),
            verbose=False,
        ) == ["1-A"]

    @staticmethod
    def test_safe_read_from_dict() -> None:
        dico = {"1": 100, "2": None}

        assert market_foil_utils.safe_read_from_dict(dico, 1) == 100
        assert market_foil_utils.safe_read_from_dict(dico, "2") is None
        assert market_foil_utils.safe_read_from_dict(dico, 3) is None

    @staticmethod
    def test_compute_unrewarding_threshold_in_gems() -> None:
        threshold = market_foil_utils.compute_unrewarding_threshold_in_gems(
            Decimal("0.30"),
            verbose=False,
        )

        assert threshold == Decimal(100)

    @staticmethod
    def test_discard_necessarily_unrewarding_app_ids() -> None:
        all_goo_details = {"1": 50, "2": 100, "3": None, "4": 200}

        rewarding = market_foil_utils.discard_necessarily_unrewarding_app_ids(
            all_goo_details,
            app_ids_with_unreliable_goo_details=["4"],
            sack_of_gems_price_in_euros=Decimal("0.30"),
            verbose=False,
        )

        assert rewarding == ["2"]

    @staticmethod
    def test_find_listing_hashes_with_unknown_goo_value() -> None:
        unknown = market_foil_utils.find_listing_hashes_with_unknown_goo_value(
            ["1-A Booster Pack", "2-B Booster Pack", "3-C Booster Pack"],
            ["3"],
            {"1": 100},
            verbose=False,
        )

        assert unknown == ["2"]


class TestFreeGamesWithTradingCardsMethods(unittest.TestCase):
    @staticmethod
    def test_format_for_asf_command_line() -> None:
        assert free_games_with_trading_cards.format_for_asf_command_line(
            {"10", "2", "1"},
        ) == ["a/1", "a/2", "a/10"]
        assert free_games_with_trading_cards.format_for_asf_command_line(
            {"2"},
            app_prefix="app/",
        ) == ["app/2"]

    @staticmethod
    def test_chunks() -> None:
        assert list(free_games_with_trading_cards.chunks([1, 2, 3, 4, 5], 2)) == [
            [1, 2],
            [3, 4],
            [5],
        ]
        assert list(free_games_with_trading_cards.chunks([], 3)) == []

    @staticmethod
    def test_group_concatenate_to_str() -> None:
        assert (
            free_games_with_trading_cards.group_concatenate_to_str(["1", "2"])
            == "addlicense ASF 1 2"
        )
        assert (
            free_games_with_trading_cards.group_concatenate_to_str(
                ["1", "2"],
                group_size=1,
            )
            == "addlicense ASF 1\naddlicense ASF 2"
        )
        assert free_games_with_trading_cards.group_concatenate_to_str([]) == ""

    @staticmethod
    def test_load_file_and_write_to_file() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "free_apps.txt")
            Path(file_name).write_text("1\n2\n3\n", encoding="utf-8")

            assert free_games_with_trading_cards.load_file(
                file_name,
                verbose=False,
            ) == ["1", "2", "3"]

            output_file = str(Path(tmp_dir) / "output.txt")

            free_games_with_trading_cards.write_to_file(
                ["1", "2"],
                output_file,
                asf_username="Wok",
                verbose=False,
            )

            assert (
                Path(output_file).read_text(encoding="utf-8") == "addlicense Wok 1 2\n"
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


class TestInventoryUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_main_is_dry_run_by_default() -> None:
        with mock.patch(
            "src.inventory_utils.create_then_sell_booster_packs_for_batch",
        ) as transaction_mock:
            inventory_utils.main()

        transaction_mock.assert_not_called()

    @staticmethod
    def test_cli_preserves_dry_run_default() -> None:
        with mock.patch("src.inventory_utils.main") as main_mock:
            inventory_utils.cli([])

        main_mock.assert_called_once_with(is_a_simulation=True)

    @staticmethod
    def test_get_steam_inventory_url() -> None:
        assert (
            inventory_utils.get_steam_inventory_url(profile_id="123")
            == "https://steamcommunity.com/profiles/123/inventory/json/753/6/"
        )
        assert (
            inventory_utils.get_steam_inventory_url(
                profile_id="123",
                app_id="440",
                context_id=2,
            )
            == "https://steamcommunity.com/profiles/123/inventory/json/440/2/"
        )

    @staticmethod
    def test_get_session_id() -> None:
        assert inventory_utils.get_session_id(cookie={"sessionid": "abc"}) == "abc"

    @staticmethod
    def test_get_booster_pack_creation_parameters() -> None:
        assert inventory_utils.get_booster_pack_creation_parameters("440", "sid") == {
            "sessionid": "sid",
            "appid": "440",
            "series": "1",
            "tradability_preference": "1",
        }
        assert (
            inventory_utils.get_booster_pack_creation_parameters(
                "440",
                "sid",
                is_marketable=False,
            )["tradability_preference"]
            == "3"
        )

    @staticmethod
    def test_get_market_sell_parameters() -> None:
        assert inventory_utils.get_market_sell_parameters("asset123", 18, "sid") == {
            "sessionid": "sid",
            "appid": "753",
            "contextid": "6",
            "assetid": "asset123",
            "amount": "1",
            "price": "18",
        }

    @staticmethod
    def test_get_request_headers() -> None:
        headers = inventory_utils.get_request_headers()

        assert headers["Origin"] == "https://steamcommunity.com"
        assert (
            headers["Content-Type"]
            == "application/x-www-form-urlencoded; charset=UTF-8"
        )


class TestMarketFoilUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_load_and_save_all_goo_details_roundtrip() -> None:
        all_goo_details = {"1": 100, "2": None}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "goo_details.json")

            assert (
                market_foil_utils.load_all_goo_details(file_name, verbose=False) == {}
            )

            market_foil_utils.save_all_goo_details(all_goo_details, file_name)

            assert (
                market_foil_utils.load_all_goo_details(file_name, verbose=False)
                == all_goo_details
            )

    @staticmethod
    def test_filter_out_listing_hashes_if_goo_details_are_already_known() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details(
                {"1": 100, "2": None},
                file_name,
            )

            filtered = market_foil_utils.filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id(
                ["1-A Booster Pack", "2-B Booster Pack", "3-C Booster Pack"],
                file_name,
                verbose=False,
            )

        assert filtered == ["2-B Booster Pack", "3-C Booster Pack"]

    @staticmethod
    def test_propagate_filter_to_representative_listing_hashes() -> None:
        assert market_foil_utils.propagate_filter_to_representative_listing_hashes(
            ["1-B Booster Pack", "2-C Booster Pack"],
            ["1-A Booster Pack"],
        ) == ["1-B Booster Pack"]

    @staticmethod
    def test_query_goo_value() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                market_foil_utils.get_steam_goo_value_url(),
                json={"goo_value": 100},
                status=200,
            )

            assert market_foil_utils.query_goo_value("753", 15, verbose=False) == 100

    @staticmethod
    def test_query_goo_value_http_error() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                market_foil_utils.get_steam_goo_value_url(),
                status=500,
            )

            assert market_foil_utils.query_goo_value("753", 15, verbose=False) is None

    @staticmethod
    def test_get_listings_for_foil_cards() -> None:
        all_listings = market_foil_utils.get_listings_for_foil_cards(
            retrieve_listings_from_scratch=False,
            verbose=False,
        )

        assert all_listings

        with mock.patch(
            "src.market_foil_utils.update_all_listings_for_foil_cards",
        ) as update_mock:
            market_foil_utils.get_listings_for_foil_cards(
                retrieve_listings_from_scratch=True,
                verbose=False,
            )

        update_mock.assert_called_once_with(start_index=0)

    @staticmethod
    def test_get_item_type_no_for_trading_cards_with_listing_details() -> None:
        assert (
            market_foil_utils.get_item_type_no_for_trading_cards(
                listing_hash="1-A Booster Pack",
                all_listing_details={"1-A Booster Pack": {"item_type_no": 7}},
                verbose=False,
            )
            == 7
        )

        with mock.patch(
            "src.market_foil_utils.update_all_listing_details",
            return_value={"1-A Booster Pack": {"item_type_no": 9}},
        ) as update_mock:
            assert (
                market_foil_utils.get_item_type_no_for_trading_cards(
                    listing_hash="1-A Booster Pack",
                    all_listing_details={},
                    verbose=False,
                )
                == 9
            )

        update_mock.assert_called_once()

    @staticmethod
    def test_determine_whether_an_arbitrage_might_exist_for_foil_cards() -> None:
        all_listings = {
            "1-A Booster Pack": {"sell_price": 10},
            "2-B Booster Pack": {"sell_price": 0},
            "3-C Booster Pack": {"sell_price": 10},
            "4-D Booster Pack": {"sell_price": 10},
            "5-E Booster Pack": {"sell_price": 10},
            "6-F Booster Pack": {"sell_price": 10},
        }
        all_goo_details = {"1": 1000, "3": 100, "4": None, "6": 1000}

        arbitrages = (
            market_foil_utils.determine_whether_an_arbitrage_might_exist_for_foil_cards(
                list(all_listings),
                all_goo_details,
                app_ids_with_unreliable_goo_details=["5"],
                app_ids_with_unknown_goo_value=["6"],
                all_listings=all_listings,
                sack_of_gems_price_in_euros=Decimal("0.40"),
                verbose=False,
            )
        )

        assert set(arbitrages) == {"1-A Booster Pack"}
        assert arbitrages["1-A Booster Pack"]["profit"] == Decimal("0.30")
        assert arbitrages["1-A Booster Pack"]["ask"] == Decimal("0.1")
        assert arbitrages["1-A Booster Pack"]["goo_amount"] == 1000
        assert arbitrages["1-A Booster Pack"]["goo_value"] == Decimal("0.4")

    @staticmethod
    def test_print_arbitrages_for_foil_cards() -> None:
        arbitrages: dict[str, dict[str, Decimal | int]] = {
            "1-A Booster Pack": {
                "profit": Decimal("0.30"),
                "ask": Decimal("0.1"),
                "goo_amount": 1000,
                "goo_value": Decimal("0.4"),
            },
            "2-B Booster Pack": {
                "profit": Decimal("0.10"),
                "ask": Decimal("0.2"),
                "goo_amount": 100,
                "goo_value": Decimal("0.3"),
            },
        }

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            market_foil_utils.print_arbitrages_for_foil_cards(
                arbitrages,
                use_numbered_bullet_points=True,
            )

        output = buffer.getvalue()
        assert "# Results for arbitrages with foil cards" in output
        assert "1.   Profit: 0.30" in output
        assert output.index("1-A Booster Pack") < output.index("2-B Booster Pack")
        assert "%20" in output

    @staticmethod
    def test_find_representative_listing_hash_for_app_id() -> None:
        groups_by_app_id = {"1": ["1-B", "1-A"], "2": ["2-C"]}

        assert (
            market_foil_utils.find_representative_listing_hash_for_app_id(
                "1",
                groups_by_app_id,
            )
            == "1-A"
        )
        assert (
            market_foil_utils.find_representative_listing_hash_for_app_id(
                "1",
                groups_by_app_id,
                listing_candidates=["1-A", "1-B"],
                dictionary_of_representative_listing_hashes={"1": ["1-B"]},
            )
            == "1-B"
        )
        assert (
            market_foil_utils.find_representative_listing_hash_for_app_id(
                "2",
                groups_by_app_id,
                listing_candidates=["1-A"],
            )
            == ""
        )

    @staticmethod
    def test_find_item_type_for_app_id() -> None:
        groups_by_app_id = {"1": ["1-A"]}

        assert (
            market_foil_utils.find_item_type_for_app_id(
                "1",
                groups_by_app_id,
                ["1-A"],
                all_listing_details={"1-A": {"item_type_no": 15}},
            )
            == 15
        )
        assert (
            market_foil_utils.find_item_type_for_app_id(
                "1",
                groups_by_app_id,
                ["1-A"],
                all_listing_details={},
            )
            is None
        )

    @staticmethod
    def test_build_dictionary_of_representative_listing_hashes() -> None:
        all_listing_details = {
            "1-A": {"item_type_no": 2},
            "1-B": {"item_type_no": 3},
            "1-C": {"other": 1},
            "2-D": {"item_type_no": 5},
        }

        assert market_foil_utils.build_dictionary_of_representative_listing_hashes(
            all_listing_details,
        ) == {"1": ["1-A", "1-B"], "2": ["2-D"]}

    @staticmethod
    def test_download_goo_value_for_app_id() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                market_foil_utils.get_steam_goo_value_url(),
                json={"goo_value": 100},
                status=200,
            )

            goo_value = market_foil_utils.download_goo_value_for_app_id(
                "1",
                {"1": ["1-A"]},
                ["1-A"],
                all_listing_details={"1-A": {"item_type_no": 15}},
                verbose=False,
            )

        assert goo_value == 100

    @staticmethod
    def test_download_missing_goo_details() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            goo_file = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details({"1": 100}, goo_file)

            with responses.RequestsMock(
                assert_all_requests_are_fired=False,
            ) as local_mock:
                local_mock.add(
                    responses.GET,
                    market_foil_utils.get_steam_goo_value_url(),
                    json={"goo_value": 50},
                    status=200,
                )

                all_goo_details = market_foil_utils.download_missing_goo_details(
                    {"1": ["1-A"], "2": ["2-B"]},
                    ["1-A", "2-B"],
                    all_listing_details={
                        "1-A": {"item_type_no": 15},
                        "2-B": {"item_type_no": 15},
                    },
                    goo_details_file_name_for_for_foil_cards=goo_file,
                    enforced_app_ids_to_process=["1"],
                    num_queries_between_save=1,
                    verbose=False,
                )

            assert all_goo_details == {"1": 50, "2": 50}
            assert market_foil_utils.load_all_goo_details(goo_file, verbose=False) == {
                "1": 50,
                "2": 50,
            }

    @staticmethod
    def test_download_missing_goo_details_nothing_to_process() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            goo_file = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details({"1": 100}, goo_file)

            all_goo_details = market_foil_utils.download_missing_goo_details(
                {"1": ["1-A"]},
                ["1-A"],
                all_listing_details={"1-A": {"item_type_no": 15}},
                goo_details_file_name_for_for_foil_cards=goo_file,
                verbose=False,
            )

        assert all_goo_details == {"1": 100}

    @staticmethod
    def test_download_missing_goo_details_retries_none_in_order() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            goo_file = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details({"1": None}, goo_file)

            def download(app_id: str, **_kwargs: object) -> int:
                return int(app_id) * 100

            with (
                mock.patch(
                    "src.market_foil_utils.download_goo_value_for_app_id",
                    side_effect=download,
                ) as download_mock,
                mock.patch(
                    "src.market_foil_utils.get_rate_limits",
                    return_value={"max_num_queries": 1, "cooldown": 0},
                ),
                mock.patch("src.rate_limit_utils.time.sleep") as sleep_mock,
            ):
                all_goo_details = market_foil_utils.download_missing_goo_details(
                    {"2": ["2-B"], "1": ["1-A"]},
                    ["1-A", "2-B"],
                    all_listing_details={
                        "1-A": {"item_type_no": 15},
                        "2-B": {"item_type_no": 15},
                    },
                    goo_details_file_name_for_for_foil_cards=goo_file,
                    verbose=False,
                )

        assert all_goo_details == {"1": 100, "2": 200}
        assert [call.kwargs["app_id"] for call in download_mock.call_args_list] == [
            "1",
            "2",
        ]
        sleep_mock.assert_called_once_with(0)

    @staticmethod
    def test_find_app_ids_with_unknown_item_type_for_their_representatives() -> None:
        unknown = market_foil_utils.find_app_ids_with_unknown_item_type_for_their_representatives(
            {"1": ["1-A"], "2": ["2-B"]},
            ["1-A", "2-B"],
            all_listing_details={"1-A": {"item_type_no": 15}},
            verbose=False,
        )

        assert unknown == ["2"]

    @staticmethod
    def test_try_again_to_download_item_type() -> None:
        with mock.patch(
            "src.market_foil_utils.update_all_listing_details",
        ) as update_mock:
            market_foil_utils.try_again_to_download_item_type(
                ["1"],
                ["1-A Booster Pack", "2-B Booster Pack"],
                "listing_details.json",
            )

        update_mock.assert_called_once_with(
            listing_hashes=["1-A Booster Pack"],
            listing_details_output_file_name="listing_details.json",
        )

    @staticmethod
    def test_try_again_to_download_goo_value() -> None:
        with mock.patch(
            "src.market_foil_utils.download_missing_goo_details",
        ) as download_mock:
            market_foil_utils.try_again_to_download_goo_value(
                ["1", "3"],
                ["1-A Booster Pack", "2-B Booster Pack"],
                {"1": ["1-A Booster Pack"]},
            )

        download_mock.assert_called_once_with(
            groups_by_app_id={"1": ["1-A Booster Pack"]},
            listing_candidates=["1-A Booster Pack", "2-B Booster Pack"],
            enforced_app_ids_to_process=["1"],
        )


MOCK_STEAM_INVENTORY = {
    "rgDescriptions": {
        "desc1": {
            "market_hash_name": "290970-1849 Booster Pack",
            "appid": "290970",
            "classid": "class1",
            "instanceid": "inst1",
            "type": "Booster Pack",
            "marketable": 1,
        },
        "desc2": {
            "market_hash_name": "440-TF2 Booster Pack",
            "appid": "440",
            "classid": "class2",
            "instanceid": "inst2",
            "type": "Booster Pack",
            "marketable": 0,
        },
    },
    "rgInventory": {
        "item1": {
            "classid": "class1",
            "instanceid": "inst1",
            "id": "asset111",
            "amount": "1",
            "pos": 1,
        },
        "item2": {
            "classid": "class2",
            "instanceid": "inst2",
            "id": "asset222",
            "amount": "1",
            "pos": 2,
        },
    },
}


class TestInventoryUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_steam_inventory_file_name() -> None:
        assert inventory_utils.get_steam_inventory_file_name("123").endswith(
            "inventory_123.json",
        )

    @staticmethod
    def test_download_and_load_steam_inventory() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                inventory_utils.get_steam_inventory_url(profile_id="123"),
                json=MOCK_STEAM_INVENTORY,
                status=200,
            )

            downloaded = inventory_utils.download_steam_inventory(
                profile_id="123",
                save_to_disk=True,
            )

            assert downloaded == MOCK_STEAM_INVENTORY

            assert (
                inventory_utils.load_steam_inventory_from_disk(profile_id="123")
                == MOCK_STEAM_INVENTORY
            )

            assert (
                inventory_utils.load_steam_inventory(
                    profile_id="123",
                    update_steam_inventory=True,
                )
                == MOCK_STEAM_INVENTORY
            )

    @staticmethod
    def test_download_steam_inventory_http_error() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                inventory_utils.get_steam_inventory_url(profile_id="123"),
                status=500,
            )

            assert (
                inventory_utils.download_steam_inventory(
                    profile_id="123",
                    save_to_disk=False,
                )
                is None
            )

    @staticmethod
    def test_load_steam_inventory_from_disk_falls_back_to_download() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                inventory_utils.get_steam_inventory_url(profile_id="999"),
                json=MOCK_STEAM_INVENTORY,
                status=200,
            )

            assert (
                inventory_utils.load_steam_inventory_from_disk(profile_id="999")
                == MOCK_STEAM_INVENTORY
            )

    @staticmethod
    def test_create_booster_pack_success() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.POST,
                inventory_utils.get_steam_booster_pack_creation_url(),
                json={"purchase_result": {"success": 1}},
                status=200,
            )

            result = inventory_utils.create_booster_pack("440", verbose=False)

        assert result == {"purchase_result": {"success": 1}}

    @staticmethod
    def test_create_booster_pack_rejects_unsuccessful_payload() -> None:
        for payload in ({"purchase_result": {"success": 0}}, {"unexpected": True}):
            with responses.RequestsMock(
                assert_all_requests_are_fired=False,
            ) as local_mock:
                local_mock.add(
                    responses.POST,
                    inventory_utils.get_steam_booster_pack_creation_url(),
                    json=payload,
                    status=200,
                )

                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    result = inventory_utils.create_booster_pack("440", verbose=False)

            assert result is None
            assert "successfully created" not in buffer.getvalue()

    @staticmethod
    def test_create_booster_pack_missing_cookie() -> None:
        with (
            mock.patch("src.inventory_utils.get_cookie_dict", return_value={}),
            pytest.raises(MissingCookieError, match="secured Steam cookie"),
        ):
            inventory_utils.create_booster_pack("440", verbose=False)

    @staticmethod
    def test_create_booster_pack_http_errors() -> None:
        for status_code in (500, 401):
            with responses.RequestsMock(
                assert_all_requests_are_fired=False,
            ) as local_mock:
                local_mock.add(
                    responses.POST,
                    inventory_utils.get_steam_booster_pack_creation_url(),
                    status=status_code,
                )

                assert inventory_utils.create_booster_pack("440", verbose=False) is None

    @staticmethod
    def test_sell_booster_pack_success() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.POST,
                inventory_utils.get_steam_market_sell_url(),
                json={"success": True, "requires_confirmation": 0},
                status=200,
            )

            result = inventory_utils.sell_booster_pack(
                asset_id="asset111",
                price_in_cents=23,
                verbose=False,
            )

        assert result == {"success": True, "requires_confirmation": 0}

    @staticmethod
    def test_sell_booster_pack_unsuccessful_result() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.POST,
                inventory_utils.get_steam_market_sell_url(),
                json={"success": False},
                status=200,
            )

            result = inventory_utils.sell_booster_pack(
                asset_id="asset111",
                price_in_cents=23,
                verbose=False,
            )

        assert result == {"success": False}

    @staticmethod
    def test_sell_booster_pack_http_error() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.POST,
                inventory_utils.get_steam_market_sell_url(),
                status=400,
            )

            assert (
                inventory_utils.sell_booster_pack(
                    asset_id="asset111",
                    price_in_cents=23,
                    verbose=False,
                )
                is None
            )

    @staticmethod
    def test_sell_booster_pack_missing_cookie() -> None:
        with (
            mock.patch("src.inventory_utils.get_cookie_dict", return_value={}),
            pytest.raises(MissingCookieError, match="secured Steam cookie"),
        ):
            inventory_utils.sell_booster_pack(
                asset_id="asset111",
                price_in_cents=23,
                verbose=False,
            )

    @staticmethod
    def test_retrieve_asset_id() -> None:
        assert (
            inventory_utils.retrieve_asset_id(
                "290970-1849 Booster Pack",
                MOCK_STEAM_INVENTORY,
                verbose=False,
            )
            == "asset111"
        )
        assert (
            inventory_utils.retrieve_asset_id(
                "440-TF2 Booster Pack",
                MOCK_STEAM_INVENTORY,
                focus_on_marketable_items=False,
                verbose=False,
            )
            == "asset222"
        )
        assert (
            inventory_utils.retrieve_asset_id(
                "440-TF2 Booster Pack",
                MOCK_STEAM_INVENTORY,
                focus_on_marketable_items=True,
                verbose=False,
            )
            == "asset222"
        )
        assert (
            inventory_utils.retrieve_asset_id(
                "999-Unknown Booster Pack",
                MOCK_STEAM_INVENTORY,
                verbose=False,
            )
            is None
        )

    @staticmethod
    def test_retrieve_asset_id_without_inventory() -> None:
        with mock.patch(
            "src.inventory_utils.load_steam_inventory",
            return_value=None,
        ):
            assert (
                inventory_utils.retrieve_asset_id(
                    "290970-1849 Booster Pack",
                    verbose=False,
                )
                is None
            )

        assert (
            inventory_utils.retrieve_asset_id(
                "290970-1849 Booster Pack",
                {},
                verbose=False,
            )
            is None
        )

    @staticmethod
    def test_create_booster_packs_for_batch() -> None:
        with mock.patch(
            "src.inventory_utils.create_booster_pack",
            side_effect=lambda app_id, **_kwargs: (
                {"appid": app_id} if app_id == "1" else None
            ),
        ):
            results = inventory_utils.create_booster_packs_for_batch(
                ["1-A Booster Pack", "2-B Booster Pack"],
            )

        assert results == {
            "1-A Booster Pack": {"appid": "1"},
            "2-B Booster Pack": None,
        }

    @staticmethod
    def test_sell_booster_packs_for_batch() -> None:
        with (
            mock.patch(
                "src.inventory_utils.load_steam_inventory",
                return_value=MOCK_STEAM_INVENTORY,
            ),
            mock.patch(
                "src.inventory_utils.sell_booster_pack",
                return_value={"success": True},
            ) as sell_mock,
        ):
            results = inventory_utils.sell_booster_packs_for_batch(
                {
                    "290970-1849 Booster Pack": 23,
                    "999-Unknown Booster Pack": 10,
                },
                update_steam_inventory=False,
            )

        assert results == {"290970-1849 Booster Pack": {"success": True}}
        sell_mock.assert_called_once_with(asset_id="asset111", price_in_cents=23)

    @staticmethod
    def test_create_then_sell_booster_packs_for_batch() -> None:
        creation_results = {"1-A Booster Pack": {"purchase_result": {"success": 1}}}
        sale_results = {"1-A Booster Pack": {"success": True}}

        with (
            mock.patch(
                "src.inventory_utils.create_booster_packs_for_batch",
                return_value=creation_results,
            ) as create_mock,
            mock.patch(
                "src.inventory_utils.sell_booster_packs_for_batch",
                return_value=sale_results,
            ) as sell_mock,
            mock.patch(
                "src.inventory_utils.update_and_save_next_creation_times",
            ) as update_mock,
        ):
            result = inventory_utils.create_then_sell_booster_packs_for_batch(
                {"1-A Booster Pack": 23},
            )

        assert result == (creation_results, sale_results)
        create_mock.assert_called_once_with(["1-A Booster Pack"])
        sell_mock.assert_called_once()
        update_mock.assert_called_once_with(creation_results)
        sell_mock.assert_called_once_with(
            {"1-A Booster Pack": 23},
            update_steam_inventory=True,
            focus_on_marketable_items=True,
            profile_id=None,
        )

    @staticmethod
    def test_create_then_sell_skips_failed_creations() -> None:
        creation_results = {
            "1-A Booster Pack": None,
            "2-B Booster Pack": {"purchase_result": {"success": 0}},
            "3-C Booster Pack": {"purchase_result": {"success": 1}},
        }
        prices = {
            "1-A Booster Pack": 10,
            "2-B Booster Pack": 20,
            "3-C Booster Pack": 30,
        }

        with (
            mock.patch(
                "src.inventory_utils.create_booster_packs_for_batch",
                return_value=creation_results,
            ),
            mock.patch(
                "src.inventory_utils.sell_booster_packs_for_batch",
                return_value={},
            ) as sell_mock,
            mock.patch("src.inventory_utils.update_and_save_next_creation_times"),
        ):
            inventory_utils.create_then_sell_booster_packs_for_batch(prices)

        assert sell_mock.call_args.args[0] == {"3-C Booster Pack": 30}

    @staticmethod
    def test_update_and_save_next_creation_times() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "next_creation_times.json")

            next_creation_times = inventory_utils.update_and_save_next_creation_times(
                {
                    "1-A Booster Pack": {"purchase_result": {"success": 1}},
                    "2-B Booster Pack": None,
                    "3-C Booster Pack": {"purchase_result": {"success": 0}},
                },
                next_creation_time_file_name=file_name,
            )

            assert set(next_creation_times) == {"1"}
            assert Path(file_name).exists()

            saved_content = Path(file_name).read_text(encoding="utf-8")

            unchanged = inventory_utils.update_and_save_next_creation_times(
                {"2-B Booster Pack": None},
                verbose=False,
                next_creation_time_file_name=file_name,
            )

            assert set(unchanged) == {"1"}
            assert Path(file_name).read_text(encoding="utf-8") == saved_content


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


class TestFreeGamesWithTradingCardsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_user_data_url() -> None:
        assert (
            free_games_with_trading_cards.get_user_data_url()
            == "https://store.steampowered.com/dynamicstore/userdata/"
        )

    @staticmethod
    def test_download_user_data() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                free_games_with_trading_cards.get_user_data_url(),
                json={"rgOwnedApps": [1, 2]},
                status=200,
            )

            assert free_games_with_trading_cards.download_user_data() == {
                "rgOwnedApps": [1, 2],
            }

        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                free_games_with_trading_cards.get_user_data_url(),
                status=500,
            )

            assert free_games_with_trading_cards.download_user_data() is None

    @staticmethod
    def test_download_owned_apps() -> None:
        with mock.patch(
            "src.free_games_with_trading_cards.download_user_data",
            return_value={"rgOwnedApps": [1, "2"]},
        ):
            assert free_games_with_trading_cards.download_owned_apps(
                verbose=False,
            ) == ["1", "2"]

        with mock.patch(
            "src.free_games_with_trading_cards.download_user_data",
            return_value=None,
        ):
            assert (
                free_games_with_trading_cards.download_owned_apps(verbose=False) == []
            )

    @staticmethod
    def test_download_free_apps_price_method() -> None:
        with mock.patch(
            "src.free_games_with_trading_cards.steamspypi.load",
            return_value={
                "a": {"appid": 1, "initialprice": 0},
                "b": {"appid": 2, "initialprice": 100},
                "c": {"appid": 3, "initialprice": None},
            },
        ):
            assert free_games_with_trading_cards.download_free_apps(
                method="price",
                verbose=False,
            ) == {"1"}

    @staticmethod
    def test_download_free_apps_genre_and_tag_methods() -> None:
        with mock.patch(
            "src.free_games_with_trading_cards.steamspypi.download",
            return_value={"10": {}, "20": {}},
        ) as download_mock:
            assert free_games_with_trading_cards.download_free_apps(
                method="genre",
                verbose=False,
            ) == {"10", "20"}
            assert free_games_with_trading_cards.download_free_apps(
                method="tag",
                verbose=False,
            ) == {"10", "20"}

        assert download_mock.call_args_list[0].args[0] == {
            "request": "genre",
            "genre": "Free to Play",
        }
        assert download_mock.call_args_list[1].args[0] == {
            "request": "tag",
            "tag": "Free to Play",
        }

    @staticmethod
    def test_load_apps_with_trading_cards() -> None:
        with mock.patch(
            "src.free_games_with_trading_cards.load_all_listings",
            return_value={"1-A Booster Pack": {}, "2-B Booster Pack": {}},
        ):
            assert free_games_with_trading_cards.load_apps_with_trading_cards(
                verbose=False,
            ) == ["1", "2"]

    @staticmethod
    def test_load_free_apps_with_trading_cards() -> None:
        with (
            mock.patch(
                "src.free_games_with_trading_cards.download_free_apps",
                side_effect=lambda method, **_kwargs: (
                    {1} if method == "price" else {"2"}
                ),
            ) as download_mock,
            mock.patch(
                "src.free_games_with_trading_cards.load_apps_with_trading_cards",
                return_value=["1", "2"],
            ),
        ):
            free_apps = free_games_with_trading_cards.load_free_apps_with_trading_cards(
                free_apps={"3"},
                list_of_methods=["price", "genre"],
                verbose=False,
            )

        assert free_apps == {"1", "2"}
        assert download_mock.call_count == 2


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


class TestSackOfGemsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_download_sack_of_gems_price() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "listing_sack_of_gems.json")

            with (
                mock.patch(
                    "src.sack_of_gems.get_listing_details",
                    return_value=({"753-Sack of Gems": {}}, HTTPStatus.OK),
                ),
                mock.patch(
                    "src.sack_of_gems.download_market_order_data",
                    return_value=(
                        Decimal("0.2"),
                        Decimal("0.4"),
                        100,
                        10,
                        "etag",
                    ),
                ),
            ):
                price = sack_of_gems.download_sack_of_gems_price(
                    file_name,
                    verbose=False,
                )

            assert price == Decimal("0.4")

            saved = json_utils.load_json(file_name)
            assert saved["753-Sack of Gems"]["ask"] == Decimal("0.4")
            assert saved["753-Sack of Gems"]["bid_volume"] == 100

    @staticmethod
    def test_download_sack_of_gems_price_http_error() -> None:
        with (
            mock.patch(
                "src.sack_of_gems.get_listing_details",
                return_value=({}, HTTPStatus.INTERNAL_SERVER_ERROR),
            ),
            pytest.raises(UnexpectedResponseError, match="Could not download"),
        ):
            sack_of_gems.download_sack_of_gems_price(verbose=False)

    @staticmethod
    def test_load_sack_of_gems_price_from_scratch() -> None:
        with mock.patch(
            "src.sack_of_gems.download_sack_of_gems_price",
            return_value=Decimal("0.40"),
        ) as download_mock:
            price = sack_of_gems.load_sack_of_gems_price(
                retrieve_gem_price_from_scratch=True,
                verbose=False,
            )

        assert price == Decimal("0.40")
        download_mock.assert_called_once()

    @staticmethod
    def test_load_sack_of_gems_price_missing_file_falls_back_to_download() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing_file = str(Path(tmp_dir) / "missing.json")

            with mock.patch(
                "src.sack_of_gems.download_sack_of_gems_price",
                return_value=Decimal("0.40"),
            ) as download_mock:
                price = sack_of_gems.load_sack_of_gems_price(
                    verbose=False,
                    sack_of_gems_listing_file_name=missing_file,
                )

        assert price == Decimal("0.40")
        download_mock.assert_called_once()

    @staticmethod
    def test_get_gem_price() -> None:
        assert sack_of_gems.get_gem_price(
            enforced_sack_of_gems_price=Decimal("0.40"),
            verbose=False,
        ) == Decimal("0.0004")

        assert sack_of_gems.get_gem_price(
            enforced_sack_of_gems_price=Decimal("0.40"),
            minimum_allowed_sack_of_gems_price=Decimal("0.50"),
            verbose=False,
        ) == Decimal("0.0005")

        assert sack_of_gems.get_gem_price(verbose=False) > 0

    @staticmethod
    def test_print_gem_price_reminder() -> None:
        with mock.patch("src.sack_of_gems.get_gem_price") as gem_price_mock:
            sack_of_gems.print_gem_price_reminder(
                enforced_sack_of_gems_price=Decimal("0.40"),
            )

            assert (
                gem_price_mock.call_args.kwargs["retrieve_gem_price_from_scratch"]
                is False
            )

            sack_of_gems.print_gem_price_reminder()

            assert (
                gem_price_mock.call_args.kwargs["retrieve_gem_price_from_scratch"]
                is True
            )

            sack_of_gems.print_gem_price_reminder(
                retrieve_gem_price_from_scratch=True,
            )

            assert (
                gem_price_mock.call_args.kwargs["retrieve_gem_price_from_scratch"]
                is True
            )

    @staticmethod
    def test_get_gem_amount_required_to_craft_badge() -> None:
        assert sack_of_gems.get_gem_amount_required_to_craft_badge() == 2000

    @staticmethod
    def test_main() -> None:
        with mock.patch(
            "src.sack_of_gems.load_sack_of_gems_price",
            return_value=Decimal("0.40"),
        ):
            assert sack_of_gems.main() is True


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


class TestMarketListingDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_steam_market_listing_url() -> None:
        assert (
            market_listing.get_steam_market_listing_url()
            == "https://steamcommunity.com/market/listings/753/511540-MoonQuest Booster Pack/render/"
        )
        assert (
            market_listing.get_steam_market_listing_url(
                listing_hash="1-A (Foil) Booster Pack",
                render_as_json=False,
                replace_spaces=True,
                replace_parenthesis=True,
            )
            == "https://steamcommunity.com/market/listings/753/1-A%20%28Foil%29%20Booster%20Pack/"
        )
        assert market_listing.get_listing_parameters() == {"currency": "3"}

    @staticmethod
    def test_fix_app_name_for_url_query() -> None:
        assert market_listing.fix_app_name_for_url_query("A%B:C") == "A%25B%3AC"
        assert (
            market_listing.fix_app_name_for_url_query("A#B?C%D:E")
            == "A%23B%3FC%25D%3AE"
        )

    @staticmethod
    def test_parse_item_type_no_from_script_missing_markers() -> None:
        assert market_listing.parse_item_type_no_from_script("no markers") is None

    @staticmethod
    def test_parse_item_type_no_from_script_invalid_assets() -> None:
        script = "var g_rgAssets = {invalid ; var g_rgListingInfo = {}"

        assert market_listing.parse_item_type_no_from_script(script) is None

    @staticmethod
    def test_parse_item_type_no_from_script_multiple_app_ids() -> None:
        assets: dict[str, dict] = {
            "753": {"6": {"123": {"owner_actions": []}}},
            "440": {"6": {"124": {"owner_actions": []}}},
        }
        script = f"var g_rgAssets = {assets} ; var g_rgListingInfo = {{}}"

        with pytest.raises(UnexpectedResponseError, match="single appID"):
            market_listing.parse_item_type_no_from_script(script)

    @staticmethod
    def test_parse_item_type_no_from_script_multiple_asset_ids() -> None:
        link_123 = "javascript:GetGooValue( '6', '123', 753, 3, 1 )"
        link_124 = "javascript:GetGooValue( '6', '124', 753, 4, 1 )"
        assets: dict[str, dict] = {
            "753": {
                "6": {
                    "123": {
                        "owner_actions": [
                            {"name": "Turn into Gems...", "link": link_123},
                        ],
                    },
                    "124": {
                        "owner_actions": [
                            {"name": "Turn into Gems...", "link": link_124},
                        ],
                    },
                },
            },
        }
        script = f"var g_rgAssets = {assets} ; var g_rgListingInfo = {{}}"

        with pytest.raises(UnexpectedResponseError, match="Conflicting owner actions"):
            market_listing.parse_item_type_no_from_script(script)

        assets["753"]["6"]["124"]["owner_actions"][0]["link"] = link_123
        script = f"var g_rgAssets = {assets} ; var g_rgListingInfo = {{}}"

        assert market_listing.parse_item_type_no_from_script(script) == 3

    @staticmethod
    def test_parse_item_type_no_from_script_multiple_javascript_links() -> None:
        assets: dict[str, dict] = {
            "753": {
                "6": {
                    "123": {
                        "owner_actions": [
                            {
                                "name": "Turn into Gems...",
                                "link": "javascript:GetGooValue( '6', '123', 753, 3, 1 )",
                            },
                            {
                                "name": "Turn into Gems...",
                                "link": "javascript:GetGooValue( '6', '123', 753, 4, 1 )",
                            },
                        ],
                    },
                },
            },
        }
        script = f"var g_rgAssets = {assets} ; var g_rgListingInfo = {{}}"

        with pytest.raises(UnexpectedResponseError, match="single javascript link"):
            market_listing.parse_item_type_no_from_script(script)

    @staticmethod
    def test_parse_item_type_no_from_script_without_javascript_link() -> None:
        assets: dict[str, dict] = {
            "753": {
                "6": {
                    "123": {
                        "owner_actions": [
                            {
                                "name": "Turn into Gems...",
                                "link": "https://example.com",
                            },
                        ],
                    },
                },
            },
        }
        script = f"var g_rgAssets = {assets} ; var g_rgListingInfo = {{}}"

        assert market_listing.parse_item_type_no_from_script(script) is None

    @staticmethod
    def test_parse_marketability_from_script() -> None:
        assert market_listing.parse_marketability_from_script('"marketable":1') is True
        assert market_listing.parse_marketability_from_script('"marketable":0') is False
        assert market_listing.parse_marketability_from_script("nothing") is None

    @staticmethod
    def test_parse_item_name_id_from_script() -> None:
        assert (
            market_listing.parse_item_name_id_from_script(
                "Market_LoadOrderSpread( 123456789 );",
            )
            == 123456789
        )
        assert market_listing.parse_item_name_id_from_script("no parens") is None

    @staticmethod
    def test_parse_item_type_from_goo_link() -> None:
        assert (
            market_listing.parse_item_type_from_goo_link(
                "javascript:GetGooValue( '6', '123', 753, 3, 1 )",
            )
            == 3
        )
        assert (
            market_listing.parse_item_type_from_goo_link("javascript:foo( '6' )")
            is None
        )
        assert market_listing.parse_item_type_from_goo_link("a,b,c,xyz") is None

    @staticmethod
    def test_parse_item_name_id_from_ssr_invalid_values() -> None:
        ssr_data = {
            "queries": [
                {
                    "state": {
                        "data": {
                            "item_nameid": "abc",
                            "marketable": "xyz",
                            "assets": {},
                        },
                    },
                },
            ],
        }
        html_doc = (
            "<html><body><script>window.SSR.renderContext = "
            + json.dumps({"queryData": json.dumps(ssr_data)})
            + ";</script></body></html>"
        )

        assert market_listing.parse_item_name_id_from_ssr(html_doc) == (
            None,
            None,
            None,
        )
        assert market_listing.parse_item_name_id_from_ssr("<html></html>") == (
            None,
            None,
            None,
        )

    @staticmethod
    def test_parse_item_name_id_empty_html() -> None:
        assert market_listing.parse_item_name_id("<html></html>") == (None, None, None)

    @staticmethod
    def test_get_listing_details_http_error() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                re.compile(r"https://steamcommunity\.com/market/listings/\d+/.*"),
                status=404,
            )

            listing_details, status_code = market_listing.get_listing_details(
                "1-A Booster Pack",
                cookie={},
            )

        assert listing_details == {}
        assert status_code == 404

    @staticmethod
    def test_get_listing_details_missing_values() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                re.compile(r"https://steamcommunity\.com/market/listings/\d+/.*"),
                body="<html><body><script>var x = 1;</script></body></html>",
                status=200,
            )

            listing_details, status_code = market_listing.get_listing_details(
                "1-A Booster Pack",
                cookie={},
            )

        assert status_code == 200
        assert listing_details["1-A Booster Pack"] == {
            "item_nameid": None,
            "is_marketable": None,
            "item_type_no": None,
        }

    @staticmethod
    def test_get_listing_details_batch_status_error() -> None:
        with mock.patch(
            "src.market_listing.get_listing_details",
            side_effect=[({"1-A": {"item_nameid": 1}}, 200), ({}, 500)],
        ):
            all_details = market_listing.get_listing_details_batch(
                ["1-A", "2-B"],
                save_to_disk=False,
            )

        assert all_details == {"1-A": {"item_nameid": 1}}

    @staticmethod
    def test_get_listing_details_batch_rate_limit() -> None:
        with (
            mock.patch(
                "src.market_listing.get_listing_details",
                side_effect=[
                    ({"1-A": {"item_nameid": 1}}, 200),
                    ({"2-B": {"item_nameid": 2}}, 200),
                ],
            ),
            mock.patch(
                "src.market_listing.get_rate_limits",
                return_value={"max_num_queries": 1, "cooldown": 0},
            ),
            mock.patch("src.rate_limit_utils.time.sleep") as sleep_mock,
        ):
            all_details = market_listing.get_listing_details_batch(
                ["1-A", "2-B"],
                save_to_disk=False,
            )

        assert set(all_details) == {"1-A", "2-B"}
        sleep_mock.assert_called_once_with(0)

    @staticmethod
    def test_update_all_listing_details() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "listing_details.json")

            with mock.patch(
                "src.market_listing.get_listing_details",
                return_value=({"1-A": {"item_nameid": 1}}, 200),
            ):
                all_details = market_listing.update_all_listing_details(
                    listing_hashes=["1-A"],
                    listing_details_output_file_name=file_name,
                )

                assert all_details == {"1-A": {"item_nameid": 1}}
                assert Path(file_name).exists()

                all_details = market_listing.update_all_listing_details(
                    listing_hashes=["1-A"],
                    listing_details_output_file_name=file_name,
                )

                assert all_details == {"1-A": {"item_nameid": 1}}

            with (
                mock.patch(
                    "src.market_listing.load_all_listings",
                    return_value={"1-A": {}},
                ),
                mock.patch(
                    "src.market_listing.get_listing_details",
                    return_value=({"1-A": {"item_nameid": 1}}, 200),
                ),
            ):
                all_details = market_listing.update_all_listing_details(
                    listing_details_output_file_name=file_name,
                )

            assert all_details == {"1-A": {"item_nameid": 1}}

    @staticmethod
    def test_load_all_listing_details() -> None:
        assert market_listing.load_all_listing_details()

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "listing_details.json")
            json_utils.save_json({"1-A": {"item_nameid": 1}}, file_name)

            assert market_listing.load_all_listing_details(file_name) == {
                "1-A": {"item_nameid": 1},
            }

    @staticmethod
    def test_get_item_nameid() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "listing_details.json")
            json_utils.save_json({"1-A": {"item_nameid": 123}}, file_name)

            assert market_listing.get_item_nameid("1-A", file_name) == 123

            with mock.patch(
                "src.market_listing.update_all_listing_details",
                return_value={"2-B": {"item_nameid": 456}},
            ) as update_mock:
                assert market_listing.get_item_nameid("2-B", file_name) == 456

                update_mock.assert_called_once()

            missing_file = str(Path(tmp_dir) / "missing.json")

            with mock.patch(
                "src.market_listing.update_all_listing_details",
                return_value={"3-C": {"item_nameid": 789}},
            ):
                assert market_listing.get_item_nameid("3-C", missing_file) == 789

    @staticmethod
    def test_get_item_nameid_batch() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "listing_details.json")
            json_utils.save_json(
                {"1-A": {"item_nameid": 1, "is_marketable": True}},
                file_name,
            )

            with mock.patch(
                "src.market_listing.update_all_listing_details",
                return_value={
                    "2-B": {"item_nameid": 2, "is_marketable": True},
                    "3-C": {"item_nameid": 3, "is_marketable": False},
                },
            ) as update_mock:
                item_nameids = market_listing.get_item_nameid_batch(
                    ["1-A", "2-B"],
                    listing_details_output_file_name=file_name,
                    listing_hashes_to_forcefully_process=["3-C"],
                )

            assert item_nameids == {
                "1-A": {"item_nameid": 1, "is_marketable": True},
                "2-B": {"item_nameid": 2, "is_marketable": True},
                "3-C": {"item_nameid": 3, "is_marketable": False},
            }
            update_mock.assert_called_once()

            missing_file = str(Path(tmp_dir) / "missing.json")

            with mock.patch(
                "src.market_listing.update_all_listing_details",
                return_value={"1-A": {"item_nameid": 1, "is_marketable": True}},
            ):
                item_nameids = market_listing.get_item_nameid_batch(
                    ["1-A"],
                    listing_details_output_file_name=missing_file,
                )

            assert item_nameids == {
                "1-A": {"item_nameid": 1, "is_marketable": True},
            }

    @staticmethod
    def test_get_item_nameid_batch_retries_none_values() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "listing_details.json")
            json_utils.save_json(
                {"1-A": {"item_nameid": None, "is_marketable": None}},
                file_name,
            )

            with mock.patch(
                "src.market_listing.update_all_listing_details",
                return_value={
                    "1-A": {"item_nameid": 1, "is_marketable": True},
                },
            ) as update_mock:
                item_nameids = market_listing.get_item_nameid_batch(
                    ["1-A"],
                    listing_details_output_file_name=file_name,
                )

        assert item_nameids == {
            "1-A": {"item_nameid": 1, "is_marketable": True},
        }
        update_mock.assert_called_once_with(
            listing_hashes=["1-A"],
            listing_details_output_file_name=file_name,
        )

    @staticmethod
    def test_update_marketability_status() -> None:
        with mock.patch(
            "src.market_listing.get_item_nameid_batch",
            return_value={"1-A": {}},
        ) as batch_mock:
            assert market_listing.update_marketability_status(["1-A"]) == {"1-A": {}}

        batch_mock.assert_called_once_with(
            listing_hashes=[],
            listing_hashes_to_forcefully_process=["1-A"],
        )


class TestMarketOrderDeepMethods(unittest.TestCase):
    @staticmethod
    def test_parse_market_order_data_variants() -> None:
        assert market_order.parse_market_order_data({"data": "not a dict"}) == (
            Decimal(-1),
            Decimal(-1),
            -1,
            -1,
        )

        bid, ask, bid_volume, ask_volume = market_order.parse_market_order_data(
            {"data": {"data": {"amtMaxBuyOrder": 20}}},
        )

        assert (bid, ask, bid_volume, ask_volume) == (
            Decimal("0.2"),
            Decimal(-1),
            -1,
            -1,
        )

        bid, ask, bid_volume, ask_volume = market_order.parse_market_order_data(
            {
                "amtMaxBuyOrder": 20.5,
                "amtMinSellOrder": 25,
                "rgCompactBuyOrders": [20, 100],
                "rgCompactSellOrders": [25, 10],
            },
        )

        assert (bid, ask, bid_volume, ask_volume) == (
            Decimal("0.205"),
            Decimal("0.25"),
            100,
            10,
        )

    @staticmethod
    def test_download_market_order_data_timeouts() -> None:
        for exception in (ReadTimeout(), ConnectionError()):
            with responses.RequestsMock(
                assert_all_requests_are_fired=False,
            ) as local_mock:
                local_mock.add(
                    responses.GET,
                    market_order.get_steam_market_order_url(),
                    body=exception,
                )

                result = market_order.download_market_order_data("1-A Booster Pack")

            assert result == (Decimal(-1), Decimal(-1), -1, -1, None)

    @staticmethod
    def test_download_market_order_data_invalid_json() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                market_order.get_steam_market_order_url(),
                body="not json",
                status=200,
            )

            result = market_order.download_market_order_data(
                "1-A Booster Pack",
                previous_market_order_data={"etag": "previous-etag"},
                verbose=True,
            )

        assert result == (Decimal(-1), Decimal(-1), -1, -1, "previous-etag")

    @staticmethod
    def test_download_market_order_data_rate_limit() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                market_order.get_steam_market_order_url(),
                status=429,
            )

            with pytest.raises(RateLimitError, match="Rate-limited by Steam"):
                market_order.download_market_order_data("1-A Booster Pack")

    @staticmethod
    def test_download_market_order_data_verbose() -> None:
        bid, ask, bid_volume, ask_volume, _etag = (
            market_order.download_market_order_data(
                "290970-1849 Booster Pack",
                verbose=True,
            )
        )

        assert (bid, ask, bid_volume, ask_volume) == (
            Decimal("0.2"),
            Decimal("0.25"),
            100,
            10,
        )

    @staticmethod
    def test_is_dummy_market_order_data() -> None:
        assert market_order.is_dummy_market_order_data(
            {
                "bid": Decimal(-1),
                "ask": Decimal(-1),
                "bid_volume": -1,
                "ask_volume": -1,
            },
        )
        assert not market_order.is_dummy_market_order_data(
            {
                "bid": Decimal("0.2"),
                "ask": Decimal(-1),
                "bid_volume": -1,
                "ask_volume": -1,
            },
        )

    @staticmethod
    def test_has_a_recent_timestamp() -> None:
        assert market_order.has_a_recent_timestamp({"update_timestamp": 100}, 50)
        assert not market_order.has_a_recent_timestamp({"update_timestamp": 100}, 150)

    @staticmethod
    def test_download_market_order_data_batch() -> None:
        badge_data = {"1": {"listing_hash": "1-A Booster Pack"}}
        download_result = (Decimal("0.2"), Decimal("0.3"), 1, 2, "etag")

        with (
            mock.patch(
                "src.market_order.get_item_nameid_batch",
                return_value={"1-A Booster Pack": {"is_marketable": True}},
            ),
            mock.patch(
                "src.market_order.force_update_sessionid",
                side_effect=lambda cookie: cookie,
            ),
            mock.patch(
                "src.market_order.download_market_order_data",
                return_value=download_result,
            ) as download_mock,
        ):
            market_order_dict = market_order.download_market_order_data_batch(
                badge_data,
                save_to_disk=False,
            )

            assert market_order_dict["1-A Booster Pack"]["bid"] == Decimal("0.2")
            assert market_order_dict["1-A Booster Pack"]["is_marketable"] is True
            assert "update_timestamp" in market_order_dict["1-A Booster Pack"]

            recent_dict = {
                "1-A Booster Pack": {
                    "bid": Decimal("0.2"),
                    "ask": Decimal("0.3"),
                    "bid_volume": 1,
                    "ask_volume": 2,
                    "update_timestamp": creation_time_utils.to_timestamp(
                        creation_time_utils.get_current_time(),
                    ),
                },
            }

            download_mock.reset_mock()

            result = market_order.download_market_order_data_batch(
                badge_data,
                market_order_dict=recent_dict,
                save_to_disk=False,
                verbose=True,
            )

            download_mock.assert_not_called()
            assert result == recent_dict

            dummy_dict = {
                "1-A Booster Pack": {
                    "bid": Decimal(-1),
                    "ask": Decimal(-1),
                    "bid_volume": -1,
                    "ask_volume": -1,
                    "update_timestamp": creation_time_utils.to_timestamp(
                        creation_time_utils.get_current_time(),
                    ),
                },
            }

            market_order.download_market_order_data_batch(
                badge_data,
                market_order_dict=dummy_dict,
                save_to_disk=False,
                allow_to_skip_dummy_data=True,
            )

            download_mock.assert_not_called()

            market_order.download_market_order_data_batch(
                badge_data,
                market_order_dict=dummy_dict,
                save_to_disk=False,
                allow_to_skip_dummy_data=False,
            )

            download_mock.assert_called_once()

    @staticmethod
    def test_download_market_order_data_batch_rate_limit() -> None:
        badge_data = {"1": {"listing_hash": "1-A Booster Pack"}}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "market_orders.json")

            with (
                mock.patch(
                    "src.market_order.get_item_nameid_batch",
                    return_value={"1-A Booster Pack": {"is_marketable": True}},
                ),
                mock.patch(
                    "src.market_order.force_update_sessionid",
                    side_effect=lambda cookie: cookie,
                ),
                mock.patch(
                    "src.market_order.download_market_order_data",
                    return_value=(Decimal("0.2"), Decimal("0.3"), 1, 2, "etag"),
                ),
                mock.patch(
                    "src.market_order.get_rate_limits",
                    return_value={"max_num_queries": 0, "cooldown": 0},
                ),
            ):
                market_order_dict = market_order.download_market_order_data_batch(
                    badge_data,
                    save_to_disk=True,
                    market_order_output_file_name=file_name,
                )

            assert Path(file_name).exists()
            assert "1-A Booster Pack" in market_order_dict

    @staticmethod
    def test_download_market_order_data_batch_cooldown_order() -> None:
        badge_data = {str(i): {"listing_hash": f"{i}-A"} for i in range(1, 4)}
        events: list[object] = []

        def record_request(*_args: object, **_kwargs: object) -> tuple:
            events.append("request")
            return Decimal("0.2"), Decimal("0.3"), 1, 2, "etag"

        with (
            mock.patch("src.market_order.get_cookie_dict", return_value={}),
            mock.patch(
                "src.market_order.force_update_sessionid",
                side_effect=lambda cookie: cookie,
            ),
            mock.patch(
                "src.market_order.get_item_nameid_batch",
                return_value={f"{i}-A": {"is_marketable": True} for i in range(1, 4)},
            ),
            mock.patch(
                "src.market_order.download_market_order_data",
                side_effect=record_request,
            ),
            mock.patch(
                "src.market_order.get_rate_limits",
                return_value={"max_num_queries": 2, "cooldown": 0},
            ),
            mock.patch(
                "src.rate_limit_utils.time.sleep",
                side_effect=lambda seconds: events.append(("sleep", seconds)),
            ),
        ):
            market_order.download_market_order_data_batch(
                badge_data,
                save_to_disk=False,
            )

        assert events == [
            "request",
            "request",
            ("sleep", 0),
            "request",
        ]

    @staticmethod
    def test_load_market_order_data() -> None:
        badge_data = {"1": {"listing_hash": "1-A Booster Pack"}}

        with (
            mock.patch(
                "src.market_order.load_market_order_data_from_disk",
                return_value={"1-A Booster Pack": {"bid": Decimal("0.2")}},
            ),
        ):
            assert market_order.load_market_order_data(
                badge_data,
                retrieve_market_orders_online=False,
            ) == {"1-A Booster Pack": {"bid": Decimal("0.2")}}

            assert market_order.load_market_order_data(
                badge_data,
                retrieve_market_orders_online=False,
                trim_output=True,
            ) == {"1-A Booster Pack": {"bid": Decimal("0.2")}}

        with (
            mock.patch(
                "src.market_order.load_market_order_data_from_disk",
                return_value={},
            ),
        ):
            assert (
                market_order.load_market_order_data(
                    badge_data,
                    retrieve_market_orders_online=False,
                    trim_output=True,
                )
                == {}
            )

        with (
            mock.patch(
                "src.market_order.load_market_order_data_from_disk",
                return_value={},
            ),
            mock.patch(
                "src.market_order.download_market_order_data_batch",
                return_value={},
            ),
            pytest.raises(MissingDataError, match="Market order data is missing"),
        ):
            market_order.load_market_order_data(
                badge_data,
                retrieve_market_orders_online=True,
                trim_output=True,
            )


class TestMarketSearchDeepMethods(unittest.TestCase):
    @staticmethod
    def test_parse_search_results_from_html_without_query_data() -> None:
        assert market_search.parse_search_results_from_html("<html></html>") == (
            None,
            [],
        )

    @staticmethod
    def test_parse_search_results_from_html_invalid_total_count() -> None:
        ssr_data = {
            "queries": [
                {
                    "state": {
                        "data": {"total_count": "abc", "results": []},
                    },
                },
            ],
        }
        html_doc = (
            "<html><body><script>window.SSR.renderContext = "
            + json.dumps({"queryData": json.dumps(ssr_data)})
            + ";</script></body></html>"
        )

        assert market_search.parse_search_results_from_html(html_doc) == (None, [])

    @staticmethod
    def test_get_all_listings_rejects_missing_total_count() -> None:
        with (
            mock.patch("src.market_search.get_cookie_dict", return_value={}),
            mock.patch(
                "src.market_search.fetch_search_route",
                return_value=({"total_count": None, "results": []}, {}, 200),
            ),
            pytest.raises(UnexpectedResponseError, match="total_count"),
        ):
            market_search.get_all_listings()

    @staticmethod
    def test_parse_price_text_to_cents_without_digits() -> None:
        assert market_search.parse_price_text_to_cents("abc") == -1
        assert market_search.parse_price_text_to_cents("1\u202f000,00€") == 100000

    @staticmethod
    def test_parse_market_action_search_results_invalid_payload() -> None:
        assert market_search.parse_market_action_search_results({"data": "x"}) == {
            "total_count": None,
            "results": [],
        }

        result = market_search.parse_market_action_search_results(
            {"data": {"results": [{"cSellOrders": 1}]}},
        )

        assert result["results"] == []

    @staticmethod
    def test_get_search_parameters_cardborder() -> None:
        params = market_search.get_search_parameters()
        assert "category_753_cardborder[]" not in params

        params = market_search.get_search_parameters(
            tag_item_class_no=market_search.get_tag_item_class_no_for_trading_cards(),
            is_foil_trading_card=True,
        )
        assert params["category_753_cardborder[]"] == "tag_cardborder_1"

        params = market_search.get_search_parameters(
            tag_item_class_no=market_search.get_tag_item_class_no_for_trading_cards(),
            is_foil_trading_card=False,
        )
        assert params["category_753_cardborder[]"] == "tag_cardborder_0"

    @staticmethod
    def test_get_market_action_search_parameters_cardborder() -> None:
        params = market_search.get_market_action_search_parameters()
        assert "753_cardborder" not in json.loads(params["qp"])[0]["filters"]

        params = market_search.get_market_action_search_parameters(
            tag_item_class_no=market_search.get_tag_item_class_no_for_trading_cards(),
        )
        filters = json.loads(params["qp"])[0]["filters"]
        assert filters["753_cardborder"] == ["tag_cardborder_1"]

    @staticmethod
    def test_get_tag_item_class_nos() -> None:
        assert market_search.get_tag_item_class_no_for_trading_cards() == 2
        assert market_search.get_tag_item_class_no_for_profile_backgrounds() == 3
        assert market_search.get_tag_item_class_no_for_emoticons() == 4
        assert market_search.get_tag_item_class_no_for_booster_packs() == 5

    @staticmethod
    def test_parse_json_response() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/invalid-json",
                body="not json",
                status=200,
            )
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/json-list",
                json=[1, 2],
                status=200,
            )
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/json-dict",
                json={"a": 1},
                status=200,
            )

            assert (
                market_search.parse_json_response(
                    requests.get("https://steamcommunity.com/invalid-json", timeout=5),
                )
                is None
            )
            assert (
                market_search.parse_json_response(
                    requests.get("https://steamcommunity.com/json-list", timeout=5),
                )
                is None
            )
            assert market_search.parse_json_response(
                requests.get("https://steamcommunity.com/json-dict", timeout=5),
            ) == {"a": 1}

    @staticmethod
    def test_parse_actions_response() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/actions-invalid",
                body="not json",
                status=200,
            )
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/actions-valid",
                json=MOCK_ACTIONS_SEARCH_DATA,
                status=200,
            )

            assert (
                market_search.parse_actions_response(
                    requests.get(
                        "https://steamcommunity.com/actions-invalid", timeout=5
                    ),
                )
                is None
            )

            parsed = market_search.parse_actions_response(
                requests.get("https://steamcommunity.com/actions-valid", timeout=5),
            )

        assert parsed is not None
        assert parsed["total_count"] == 1

    @staticmethod
    def test_parse_ssr_response() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/search-page",
                body=MOCK_SEARCH_PAGE_HTML,
                status=200,
            )

            parsed = market_search.parse_ssr_response(
                requests.get("https://steamcommunity.com/search-page", timeout=5),
            )

        assert parsed == {
            "total_count": 1,
            "results": [
                {
                    "hash_name": "290970-1849 Booster Pack",
                    "sell_listings": 1,
                    "sell_price": 98,
                    "sell_price_text": "0,98€",
                },
            ],
        }

    @staticmethod
    def test_fetch_search_route() -> None:
        cookie = {"sessionid": "abc"}

        with responses.RequestsMock(assert_all_requests_are_fired=False) as local_mock:
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/route-connection-error",
                body=ConnectionError(),
            )
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/route-error",
                status=500,
            )
            local_mock.add(
                responses.GET,
                "https://steamcommunity.com/route-ok",
                json={"a": 1},
                status=200,
            )

            result, _cookie, status_code = market_search.fetch_search_route(
                "https://steamcommunity.com/route-connection-error",
                {},
                cookie=cookie,
                parse_response=market_search.parse_json_response,
            )

            assert (result, status_code) == (None, None)

            result, _cookie, status_code = market_search.fetch_search_route(
                "https://steamcommunity.com/route-error",
                {},
                cookie=cookie,
                parse_response=market_search.parse_json_response,
            )

            assert (result, status_code) == (None, 500)

            result, _cookie, status_code = market_search.fetch_search_route(
                "https://steamcommunity.com/route-ok",
                {},
                cookie=cookie,
                parse_response=market_search.parse_json_response,
            )

            assert (result, status_code) == ({"a": 1}, 200)


class TestCreationTimeUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_fill_in_badges_with_next_creation_times_loaded_from_disk() -> None:
        with mock.patch(
            "src.creation_time_utils.load_next_creation_time_data",
            return_value={"1": "new_time"},
        ):
            badge_data = {
                "1": {"name": "A", "next_creation_time": None},
                "2": {"name": "B", "next_creation_time": None},
            }

            filled = creation_time_utils.fill_in_badges_with_next_creation_times_loaded_from_disk(
                badge_data,
            )

            assert filled["1"]["next_creation_time"] == "new_time"
            assert filled["2"]["next_creation_time"] is None

            filled = creation_time_utils.fill_in_badges_with_next_creation_times_loaded_from_disk(
                {"1": {"name": "A", "next_creation_time": "old_time"}},
            )

            assert filled["1"]["next_creation_time"] == "new_time"

    @staticmethod
    def test_get_time_struct_from_str_leap_year() -> None:
        with mock.patch(
            "src.creation_time_utils.get_current_time",
            return_value=datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC),
        ):
            time_struct = creation_time_utils.get_time_struct_from_str(
                "29 Feb @ 12:00pm",
            )

        assert (time_struct.year, time_struct.month, time_struct.day) == (2024, 2, 29)

        with (
            mock.patch(
                "src.creation_time_utils.get_current_time",
                return_value=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
            ),
            pytest.raises(
                ValueError, match=r"day is out of range|day 29 must be in range"
            ),
        ):
            creation_time_utils.get_time_struct_from_str("29 Feb @ 12:00pm")

    @staticmethod
    def test_determine_whether_a_booster_pack_can_be_crafted_last_year() -> None:
        current_time = datetime.datetime(2026, 6, 1, 12, 0, tzinfo=datetime.UTC)

        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": "14 Sep @ 10:48pm"},
                current_time,
            )
            is True
        )

    @staticmethod
    def test_get_formatted_time_and_timestamp() -> None:
        date = datetime.datetime(2026, 9, 14, 22, 48, tzinfo=datetime.UTC)

        assert creation_time_utils.get_formatted_time(date) == "14 Sep @ 10:48PM"
        assert (
            creation_time_utils.to_timestamp(
                datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
            )
            == 1767225600
        )


class TestPersonalInfoDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_steam_cookie_file_name() -> None:
        assert personal_info.get_steam_cookie_file_name().endswith(
            "personal_info.json",
        )

    @staticmethod
    def test_update_cookie_dict_with_new_field() -> None:
        assert personal_info.update_cookie_dict(
            {"a": "1"},
            {"b": "2"},
            verbose=True,
        ) == {"a": "1", "b": "2"}

    @staticmethod
    def test_main() -> None:
        personal_info.main()


class TestParsingUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_parse_javascript_one_liner_verbose() -> None:
        badges_as_str = '[{"appid":996580,"name":"Spyro","series":1,"price":"400","unavailable":true,"available_at_time":"4 Sep @ 7:06pm"}]'

        badge_creation_details = parsing_utils.parse_javascript_one_liner(
            badges_as_str,
            verbose=True,
        )

        assert badge_creation_details["996580"]["gem_value"] == 400

    @staticmethod
    def test_parse_augmented_steam_drop_down_menu_verbose() -> None:
        lines = [
            '<option value="33680" class="available">Eversion - 1000 Gems</option>'
        ]

        badge_creation_details = parsing_utils.parse_augmented_steam_drop_down_menu(
            lines,
            verbose=True,
        )

        assert badge_creation_details["33680"]["gem_value"] == 1000

    @staticmethod
    def test_parse_badge_creation_details_verbose() -> None:
        assert parsing_utils.parse_badge_creation_details(
            from_javascript=True,
            verbose=True,
        )
        assert parsing_utils.parse_badge_creation_details(
            from_javascript=False,
            verbose=True,
        )


class TestUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_remaining_file_name_helpers() -> None:
        assert utils.get_listing_details_output_file_name().endswith(
            "listing_details.json",
        )
        assert utils.get_listing_details_output_file_name_for_profile_backgrounds().endswith(
            "listing_details_for_profile_backgrounds.json",
        )
        assert utils.get_listing_details_output_file_name_for_emoticons().endswith(
            "listing_details_for_emoticons.json",
        )
        assert utils.get_listing_details_output_file_name_for_foil_cards().endswith(
            "listing_details_for_foil_cards.json",
        )
        assert utils.get_listing_output_file_name_for_profile_backgrounds().endswith(
            "listings_for_profile_backgrounds.json",
        )
        assert utils.get_market_order_file_name_for_profile_backgrounds().endswith(
            "market_orders_for_profile_backgrounds.json",
        )
        assert utils.get_market_order_file_name_for_emoticons().endswith(
            "market_orders_for_emoticons.json",
        )


class TestDownloadSteamCardExchangeDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_steamcardexchange_api_params() -> None:
        params = download_steam_card_exchange.get_steamcardexchange_api_params()

        assert "GetBoosterPrices" in params
        assert "_" in params

    @staticmethod
    def test_main() -> None:
        with mock.patch(
            "src.download_steam_card_exchange.load_data_from_steam_card_exchange",
            return_value={"data": []},
        ):
            assert download_steam_card_exchange.main() is True

        with mock.patch(
            "src.download_steam_card_exchange.download_data_from_steam_card_exchange",
            return_value={"data": []},
        ):
            assert download_steam_card_exchange.main(force_update=True) is True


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


class TestBatchCreatePacksDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_manually_selected_app_ids() -> None:
        assert len(batch_create_packs.get_manually_selected_app_ids()) == 3

    @staticmethod
    def test_filter_app_ids_based_on_badge_data() -> None:
        filtered_badge_data = {
            "1286830": {"name": "B", "listing_hash": "1286830-B Booster Pack"},
            "33680": {"name": "A", "listing_hash": "33680-A Booster Pack"},
        }

        app_ids, _data = batch_create_packs.filter_app_ids_based_on_badge_data(
            ["1286830", "33680", "999"],
            filtered_badge_data=filtered_badge_data,
        )

        assert app_ids == ["33680", "1286830"]

        with mock.patch(
            "src.batch_create_packs.get_filtered_badge_data",
            return_value=filtered_badge_data,
        ) as get_data_mock:
            app_ids, _data = batch_create_packs.filter_app_ids_based_on_badge_data(
                ["1286830"],
            )

        assert app_ids == ["1286830"]
        get_data_mock.assert_called_once_with(
            retrieve_listings_from_scratch=False,
            enforced_sack_of_gems_price=None,
            minimum_allowed_sack_of_gems_price=None,
            quick_check_with_tracked_booster_packs=False,
            check_ask_price=False,
            from_javascript=True,
        )

    @staticmethod
    def test_create_packs_for_app_ids() -> None:
        filtered_badge_data = {
            "1286830": {
                "name": "A",
                "listing_hash": "1286830-A Booster Pack",
                "gem_price": Decimal("0.5"),
            },
        }

        with (
            mock.patch(
                "src.batch_create_packs.create_booster_pack",
                return_value={"purchase_result": {"success": 1}},
            ) as create_mock,
            mock.patch(
                "src.batch_create_packs.update_and_save_next_creation_times",
                return_value={"1286830": "14 Sep @ 10:48pm"},
            ),
        ):
            creation_results, next_creation_times = (
                batch_create_packs.create_packs_for_app_ids(
                    ["1286830", "999"],
                    filtered_badge_data=filtered_badge_data,
                    is_a_simulation=False,
                    verbose=True,
                )
            )

        assert creation_results == {
            "1286830-A Booster Pack": {"purchase_result": {"success": 1}}
        }
        assert next_creation_times == {"1286830": "14 Sep @ 10:48pm"}
        create_mock.assert_called_once_with(app_id="1286830", is_marketable=True)

        with mock.patch(
            "src.batch_create_packs.update_and_save_next_creation_times",
            return_value={},
        ):
            creation_results, next_creation_times = (
                batch_create_packs.create_packs_for_app_ids(
                    ["1286830"],
                    filtered_badge_data=filtered_badge_data,
                    is_a_simulation=True,
                    verbose=True,
                )
            )

        assert creation_results == {"1286830-A Booster Pack": None}
        assert next_creation_times == {}


class TestInventoryUtilsDeepMethods2(unittest.TestCase):
    @staticmethod
    def test_get_my_steam_profile_id() -> None:
        assert inventory_utils.get_my_steam_profile_id() == "dummy_steamLoginSecure"

    @staticmethod
    def test_get_steam_inventory_url_default_profile() -> None:
        assert (
            inventory_utils.get_steam_inventory_url()
            == "https://steamcommunity.com/profiles/dummy_steamLoginSecure/inventory/json/753/6/"
        )

    @staticmethod
    def test_get_session_id_default_cookie() -> None:
        assert inventory_utils.get_session_id() == "dummy_sessionid"


if __name__ == "__main__":
    unittest.main()
