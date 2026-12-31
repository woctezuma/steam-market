import json
import unittest
from unittest import mock

import pytest
import requests
import responses
from requests.exceptions import ConnectionError

from src import (
    market_search,
)
from src.exceptions import (
    MaxConsecutiveFailuresError,
    UnexpectedResponseError,
)
from tests.helpers import (
    MOCK_ACTIONS_SEARCH_DATA,
    MOCK_SEARCH_PAGE_HTML,
)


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

        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
            for url in (
                "https://steamcommunity.com/market/search/render/",
                "https://steamcommunity.com/market/actions",
                "https://steamcommunity.com/market/search/",
            ):
                local_mock.add(responses.GET, url, body=ConnectionError())

            with pytest.raises(MaxConsecutiveFailuresError):
                market_search.get_all_listings()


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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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

        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
