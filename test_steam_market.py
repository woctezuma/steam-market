import contextlib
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
    batch_create_packs,
    creation_time_utils,
    drop_rate_estimates,
    market_listing,
    market_order,
    market_search,
    market_utils,
    parsing_utils,
    personal_info,
    sack_of_gems,
    transaction_fee,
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


if __name__ == "__main__":
    unittest.main()
