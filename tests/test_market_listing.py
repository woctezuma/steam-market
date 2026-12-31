import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests
import responses

from src import (
    json_utils,
    market_listing,
)
from tests.helpers import (
    MOCK_LISTING_HTML,
    MOCK_LISTING_HTML_SSR,
)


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

        assert market_listing.parse_item_type_no_from_script(script) is None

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

        assert market_listing.parse_item_type_no_from_script(script) is None

        assets["753"]["6"]["124"]["owner_actions"][0]["link"] = link_124.replace(
            ", 4,",
            ", 3,",
        )
        script = f"var g_rgAssets = {assets} ; var g_rgListingInfo = {{}}"

        assert market_listing.parse_item_type_no_from_script(script) is None

        del assets["753"]["6"]["124"]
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

        assert market_listing.parse_item_type_no_from_script(script) is None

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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
        refresh_failures: set[str] = set()
        sleep_mock = mock.Mock()
        with mock.patch(
            "src.market_listing.get_listing_details_with_retry_info",
            side_effect=[
                ({"1-A": {"item_nameid": 1}}, 200, None),
                ({}, 500, None),
                ({}, 500, None),
                ({}, 500, None),
                ({"3-C": {"item_nameid": 3}}, 200, None),
            ],
        ):
            all_details = market_listing.get_listing_details_batch(
                ["1-A", "2-B", "3-C"],
                save_to_disk=False,
                retry_backoff_seconds=0.5,
                sleep=sleep_mock,
                refresh_failures=refresh_failures,
            )

        assert all_details == {
            "1-A": {"item_nameid": 1},
            "3-C": {"item_nameid": 3},
        }
        assert refresh_failures == {"2-B"}
        assert sleep_mock.call_args_list == [mock.call(0.5), mock.call(1.0)]

    @staticmethod
    def test_get_listing_details_batch_rate_limit() -> None:
        with (
            mock.patch(
                "src.market_listing.get_listing_details_with_retry_info",
                side_effect=[
                    ({"1-A": {"item_nameid": 1}}, 200, None),
                    ({"2-B": {"item_nameid": 2}}, 200, None),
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
    def test_get_listing_details_batch_saves_on_cooldown() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "listing_details.json")
            saved_snapshots: list[dict] = []

            def save_and_snapshot(data: dict, file_name: str) -> None:
                saved_snapshots.append(dict(data))
                json_utils.save_json(data, file_name)

            with (
                mock.patch(
                    "src.market_listing.get_listing_details_with_retry_info",
                    side_effect=[
                        ({"1-A": {"item_nameid": 1}}, 200, None),
                        ({"2-B": {"item_nameid": 2}}, 200, None),
                    ],
                ),
                mock.patch(
                    "src.market_listing.get_rate_limits",
                    return_value={"max_num_queries": 1, "cooldown": 0},
                ),
                mock.patch("src.rate_limit_utils.time.sleep") as sleep_mock,
                mock.patch(
                    "src.market_listing.save_json",
                    side_effect=save_and_snapshot,
                ),
            ):
                all_details = market_listing.get_listing_details_batch(
                    ["1-A", "2-B"],
                    save_to_disk=True,
                    listing_details_output_file_name=file_name,
                )

            assert [set(snapshot) for snapshot in saved_snapshots] == [
                {"1-A"},
                {"1-A", "2-B"},
            ]
            assert json_utils.load_json(file_name) == all_details
            sleep_mock.assert_called_once_with(0)

    @staticmethod
    def test_update_all_listing_details() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "listing_details.json")

            with mock.patch(
                "src.market_listing.get_listing_details_with_retry_info",
                return_value=({"1-A": {"item_nameid": 1}}, 200, None),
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
                    "src.market_listing.get_listing_details_with_retry_info",
                    return_value=({"1-A": {"item_nameid": 1}}, 200, None),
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
        update_mock.assert_called_once()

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


def test_force_goo_metadata_refresh_reprocesses_valid_cached_details() -> None:
    listing_hash = "1-A"
    cached_details = {
        listing_hash: {
            "item_nameid": 1,
            "is_marketable": True,
            "item_type_no": 15,
            "goo_app_id": "1",
            "border_color_no": 1,
        },
    }
    refreshed_details = {
        listing_hash: {
            "item_nameid": 2,
            "is_marketable": True,
            "item_type_no": 15,
            "goo_app_id": "1",
            "border_color_no": 1,
        },
    }
    with tempfile.TemporaryDirectory() as tmp_dir:
        file_name = str(Path(tmp_dir) / "listing_details.json")
        json_utils.save_json(cached_details, file_name)

        with mock.patch(
            "src.market_listing.update_all_listing_details",
            return_value=refreshed_details,
        ) as update_mock:
            cached = market_listing.get_item_nameid_batch(
                [listing_hash],
                listing_details_output_file_name=file_name,
                require_goo_metadata=True,
            )
            update_mock.assert_not_called()

            refreshed = market_listing.get_item_nameid_batch(
                [listing_hash],
                listing_details_output_file_name=file_name,
                require_goo_metadata=True,
                force_goo_metadata_refresh=True,
            )

    assert cached[listing_hash]["item_nameid"] == 1
    assert refreshed[listing_hash]["item_nameid"] == 2
    update_mock.assert_called_once()


def test_failed_listing_refresh_preserves_valid_cached_details() -> None:
    listing_hash = "1-A"
    previous = {
        listing_hash: {
            "item_nameid": 1,
            "is_marketable": True,
            "item_type_no": 15,
            "goo_app_id": "1",
            "border_color_no": 1,
            "fetched_at": 10.0,
        },
    }
    failures: set[str] = set()
    with mock.patch(
        "src.market_listing.get_listing_details_with_retry_info",
        return_value=(
            {
                listing_hash: {
                    "item_nameid": None,
                    "is_marketable": None,
                    "item_type_no": None,
                },
            },
            200,
            None,
        ),
    ):
        result = market_listing.get_listing_details_batch(
            [listing_hash],
            previous,
            save_to_disk=False,
            record_freshness=True,
            clock=lambda: 100.0,
            refresh_failures=failures,
        )

    assert result == previous
    assert result[listing_hash]["fetched_at"] == 10.0
    assert failures == {listing_hash}

    failures.clear()
    with mock.patch(
        "src.market_listing.get_listing_details_with_retry_info",
        return_value=({}, 500, None),
    ):
        result = market_listing.get_listing_details_batch(
            [listing_hash],
            previous,
            save_to_disk=False,
            max_retries=0,
            refresh_failures=failures,
        )
    assert result == previous
    assert failures == {listing_hash}


def test_listing_metadata_ttl_uses_fetched_at_and_missing_timestamps_are_stale() -> (
    None
):
    listing_hash = "1-A"
    cached = {
        listing_hash: {
            "item_nameid": 1,
            "is_marketable": True,
            "item_type_no": 15,
            "goo_app_id": "1",
            "border_color_no": 1,
            "fetched_at": 10.0,
        },
    }
    with tempfile.TemporaryDirectory() as tmp_dir:
        file_name = str(Path(tmp_dir) / "listing_details.json")
        json_utils.save_json(cached, file_name)
        with mock.patch(
            "src.market_listing.update_all_listing_details",
            return_value=cached,
        ) as update_mock:
            market_listing.get_item_nameid_batch(
                [listing_hash],
                listing_details_output_file_name=file_name,
                require_goo_metadata=True,
                cache_ttl_seconds=50,
                clock=lambda: 20.0,
            )
            update_mock.assert_not_called()

            market_listing.get_item_nameid_batch(
                [listing_hash],
                listing_details_output_file_name=file_name,
                require_goo_metadata=True,
                cache_ttl_seconds=50,
                clock=lambda: 100.0,
            )
            update_mock.assert_called_once()

            update_mock.reset_mock()
            del cached[listing_hash]["fetched_at"]
            json_utils.save_json(cached, file_name)
            market_listing.get_item_nameid_batch(
                [listing_hash],
                listing_details_output_file_name=file_name,
                require_goo_metadata=True,
                cache_ttl_seconds=50,
                clock=lambda: 20.0,
            )
            update_mock.assert_called_once()


def test_listing_retry_after_header_controls_backoff() -> None:
    sleep_mock = mock.Mock()
    with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
        url_pattern = re.compile(r"https://steamcommunity\.com/market/listings/.*")
        local_mock.add(
            responses.GET,
            url_pattern,
            status=429,
            headers={"Retry-After": "9"},
        )
        local_mock.add(
            responses.GET,
            url_pattern,
            body="<html><body><script>var x = 1;</script></body></html>",
            status=200,
        )

        result = market_listing.get_listing_details_batch(
            ["1-A"],
            save_to_disk=False,
            max_retries=1,
            retry_backoff_seconds=0.5,
            clock=lambda: 1000.0,
            sleep=sleep_mock,
        )
        call_count = len(local_mock.calls)

    assert call_count == 2
    sleep_mock.assert_called_once_with(9.0)
    assert result["1-A"]["item_nameid"] is None


def test_non_retryable_listing_status_is_not_retried() -> None:
    failures: set[str] = set()
    with mock.patch(
        "src.market_listing.get_listing_details_with_retry_info",
        side_effect=[({}, 404, None), ({"2-B": {"item_nameid": 2}}, 200, None)],
    ) as get_mock:
        result = market_listing.get_listing_details_batch(
            ["1-A", "2-B"],
            save_to_disk=False,
            max_retries=3,
            refresh_failures=failures,
        )

    assert get_mock.call_count == 2
    assert result == {"2-B": {"item_nameid": 2}}
    assert failures == {"1-A"}


def test_malformed_listing_response_preserves_previous_without_retry() -> None:
    listing_hash = "1-A"
    previous = {
        listing_hash: {
            "item_nameid": 1,
            "is_marketable": True,
            "item_type_no": 15,
            "goo_app_id": "1",
            "border_color_no": 1,
            "fetched_at": 10.0,
        },
    }
    failures: set[str] = set()
    with mock.patch(
        "src.market_listing.get_listing_details_with_retry_info",
        side_effect=ValueError("malformed HTML"),
    ) as get_mock:
        result = market_listing.get_listing_details_batch(
            [listing_hash],
            previous,
            save_to_disk=False,
            max_retries=3,
            refresh_failures=failures,
        )

    assert get_mock.call_count == 1
    assert result == previous
    assert failures == {listing_hash}


def test_request_exception_is_retried_and_single_lookup_fails_closed() -> None:
    with mock.patch(
        "src.market_listing.get_listing_details_with_retry_info",
        side_effect=requests.RequestException("temporary"),
    ) as get_mock:
        result = market_listing.get_listing_details_batch(
            ["1-A"],
            save_to_disk=False,
            max_retries=1,
            sleep=mock.Mock(),
        )
    assert result == {}
    assert get_mock.call_count == 2

    with tempfile.TemporaryDirectory() as tmp_dir:
        file_name = str(Path(tmp_dir) / "listing_details.json")
        json_utils.save_json({}, file_name)
        with mock.patch(
            "src.market_listing.update_all_listing_details",
            return_value={},
        ):
            assert market_listing.get_item_nameid("1-A", file_name) is None
