import contextlib
import datetime
import io
import json
import re
import shutil
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import requests
import responses
from requests.exceptions import ConnectionError

import market_arbitrage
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
    market_buzz_utils,
    market_foil_utils,
    market_gamble_utils,
    market_listing,
    market_order,
    market_search,
    market_utils,
    parsing_utils,
    personal_info,
    sack_of_gems,
    tag_utils,
    transaction_fee,
    update_booster_game_creator,
    utils,
)
from src.exceptions import MaxConsecutiveFailuresError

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


class TestMarketArbitrageMethods(unittest.TestCase):
    @staticmethod
    def test_apply_workflow() -> None:
        flag = market_arbitrage.apply_workflow(
            retrieve_listings_from_scratch=False,
            retrieve_market_orders_online=False,
        )

        assert flag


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

            with pytest.raises(TypeError, match="not JSON serializable"):
                json_utils.save_json({"bad": {1, 2}}, file_name)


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


if __name__ == "__main__":
    unittest.main()
