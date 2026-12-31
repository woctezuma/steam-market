import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import responses

from src import (
    inventory_utils,
)
from src.exceptions import (
    MissingCookieError,
)
from tests.helpers import (
    MOCK_STEAM_INVENTORY,
)


def make_inventory(
    listing_hash: str,
    asset_ids: list[str],
    *,
    marketable: int = 1,
) -> dict[str, Any]:
    return {
        "rgDescriptions": {
            "description": {
                "market_hash_name": listing_hash,
                "appid": "1",
                "classid": "class",
                "instanceid": "instance",
                "type": "Booster Pack",
                "marketable": marketable,
            },
        },
        "rgInventory": {
            asset_id: {
                "id": asset_id,
                "classid": "class",
                "instanceid": "instance",
                "amount": "1",
                "pos": index,
            }
            for index, asset_id in enumerate(asset_ids, start=1)
        },
    }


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


class TestInventoryUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_steam_inventory_file_name() -> None:
        assert inventory_utils.get_steam_inventory_file_name("123").endswith(
            "inventory_123.json",
        )

    @staticmethod
    def test_download_and_load_steam_inventory() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
    def test_download_steam_inventory_rejects_invalid_responses() -> None:
        for response_kwargs in ({"json": []}, {"body": "not-json"}):
            with responses.RequestsMock(
                assert_all_requests_are_fired=True,
            ) as local_mock:
                local_mock.add(
                    responses.GET,
                    inventory_utils.get_steam_inventory_url(profile_id="123"),
                    status=200,
                    **response_kwargs,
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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
                assert_all_requests_are_fired=True,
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
                assert_all_requests_are_fired=True,
            ) as local_mock:
                local_mock.add(
                    responses.POST,
                    inventory_utils.get_steam_booster_pack_creation_url(),
                    status=status_code,
                )

                assert inventory_utils.create_booster_pack("440", verbose=False) is None

    @staticmethod
    def test_sell_booster_pack_success() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
            is None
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
    def test_find_asset_ids_for_listing_returns_all_candidates() -> None:
        inventory = make_inventory("1-A", ["asset2", "asset1"])

        assert inventory_utils.find_asset_ids_for_listing("1-A", inventory) == [
            "asset1",
            "asset2",
        ]
        assert (
            inventory_utils.retrieve_asset_id("1-A", inventory, verbose=False) is None
        )

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            assert inventory_utils.retrieve_asset_id("1-A", inventory) is None
            assert inventory_utils.retrieve_asset_id("missing", inventory) is None

        assert "2 eligible asset IDs" in buffer.getvalue()
        assert "no eligible asset ID" in buffer.getvalue()

    @staticmethod
    def test_find_asset_ids_for_listing_rejects_conflicting_descriptions() -> None:
        inventory = make_inventory("1-A", ["asset1"])
        description = inventory["rgDescriptions"]["description"]
        inventory["rgDescriptions"]["conflict"] = {
            **description,
            "marketable": 0,
        }

        assert inventory_utils.find_asset_ids_for_listing("1-A", inventory) == []

    @staticmethod
    def test_find_asset_ids_for_listing_skips_malformed_entries() -> None:
        inventory = make_inventory("1-A", ["asset1"])
        inventory["rgDescriptions"]["description"]["marketable"] = " true "
        inventory["rgDescriptions"]["non_dict"] = None
        inventory["rgDescriptions"]["broken"] = {"market_hash_name": "1-A"}
        inventory["rgInventory"]["non_dict"] = None
        inventory["rgInventory"]["broken"] = {"classid": "class"}

        assert inventory_utils.find_asset_ids_for_listing("1-A", inventory) == [
            "asset1",
        ]
        assert inventory_utils.find_asset_ids_for_listing("1-A", {}) == []

    @staticmethod
    def test_find_new_asset_ids_for_listings_requires_a_unique_diff() -> None:
        before = make_inventory("1-A", ["old"])
        after = make_inventory("1-A", ["old", "new"])

        assert inventory_utils.find_new_asset_ids_for_listings(
            ["1-A"],
            before,
            after,
        ) == {"1-A": "new"}

        ambiguous = make_inventory("1-A", ["old", "new1", "new2"])
        assert (
            inventory_utils.find_new_asset_ids_for_listings(
                ["1-A"],
                before,
                ambiguous,
            )
            == {}
        )
        assert (
            inventory_utils.find_new_asset_ids_for_listings(
                ["1-A"],
                None,
                after,
            )
            == {}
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

        assert results == {
            "290970-1849 Booster Pack": {"success": True},
            "999-Unknown Booster Pack": None,
        }
        sell_mock.assert_called_once_with(asset_id="asset111", price_in_cents=23)

    @staticmethod
    def test_sell_booster_packs_for_batch_skips_ambiguous_candidates() -> None:
        inventory = make_inventory("1-A", ["old", "new"])

        with mock.patch("src.inventory_utils.sell_booster_pack") as sell_mock:
            results = inventory_utils.sell_booster_packs_for_batch(
                {"1-A": 10},
                steam_inventory=inventory,
            )

        assert results == {"1-A": None}
        sell_mock.assert_not_called()

    @staticmethod
    def test_sell_booster_packs_for_batch_validates_explicit_asset_id() -> None:
        inventory = make_inventory("1-A", ["old", "new"])

        with mock.patch(
            "src.inventory_utils.sell_booster_pack",
            return_value={"success": True},
        ) as sell_mock:
            results = inventory_utils.sell_booster_packs_for_batch(
                {"1-A": 10},
                asset_ids_by_listing_hash={"1-A": "new"},
                steam_inventory=inventory,
            )

        assert results == {"1-A": {"success": True}}
        sell_mock.assert_called_once_with(asset_id="new", price_in_cents=10)

        with mock.patch("src.inventory_utils.sell_booster_pack") as sell_mock:
            results = inventory_utils.sell_booster_packs_for_batch(
                {"1-A": 10},
                asset_ids_by_listing_hash={"1-A": "missing"},
                steam_inventory=inventory,
            )

        assert results == {"1-A": None}
        sell_mock.assert_not_called()

    @staticmethod
    def test_sell_booster_packs_for_batch_excludes_unavailable_asset_ids() -> None:
        inventory = make_inventory("1-A", ["shared"])
        description = inventory["rgDescriptions"]["description"]
        inventory["rgDescriptions"]["second"] = {
            **description,
            "market_hash_name": "2-B",
        }

        for requires_confirmation in (0, 1):
            sale_result = {
                "success": True,
                "requires_confirmation": requires_confirmation,
            }
            with mock.patch(
                "src.inventory_utils.sell_booster_pack",
                return_value=sale_result,
            ) as sell_mock:
                results = inventory_utils.sell_booster_packs_for_batch(
                    {"1-A": 10, "2-B": 20},
                    asset_ids_by_listing_hash={"1-A": "shared", "2-B": "shared"},
                    steam_inventory=inventory,
                )

            assert results == {"1-A": sale_result, "2-B": None}
            sell_mock.assert_called_once_with(asset_id="shared", price_in_cents=10)

    @staticmethod
    def test_create_then_sell_booster_packs_for_batch() -> None:
        listing_hash = "1-A Booster Pack"
        before = make_inventory(listing_hash, ["old"])
        after = make_inventory(listing_hash, ["old", "new"])
        creation_results = {listing_hash: {"purchase_result": {"success": 1}}}
        sale_results = {listing_hash: {"success": True}}

        with (
            mock.patch(
                "src.inventory_utils.load_steam_inventory",
                side_effect=[before, after],
            ) as load_mock,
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
                {listing_hash: 23},
            )

        assert result == (creation_results, sale_results)
        assert load_mock.call_count == 2
        create_mock.assert_called_once_with([listing_hash])
        sell_mock.assert_called_once_with(
            {listing_hash: 23},
            update_steam_inventory=True,
            focus_on_marketable_items=True,
            profile_id=None,
            asset_ids_by_listing_hash={listing_hash: "new"},
            steam_inventory=after,
        )
        update_mock.assert_called_once_with(creation_results)

    @staticmethod
    def test_create_then_sell_skips_sale_when_all_creations_fail() -> None:
        listing_hash = "1-A Booster Pack"
        creation_results = {listing_hash: None}
        before = make_inventory(listing_hash, ["old"])

        with (
            mock.patch(
                "src.inventory_utils.load_steam_inventory",
                return_value=before,
            ) as load_mock,
            mock.patch(
                "src.inventory_utils.create_booster_packs_for_batch",
                return_value=creation_results,
            ),
            mock.patch(
                "src.inventory_utils.sell_booster_packs_for_batch",
            ) as sell_mock,
            mock.patch("src.inventory_utils.update_and_save_next_creation_times"),
        ):
            result = inventory_utils.create_then_sell_booster_packs_for_batch(
                {listing_hash: 23},
            )

        assert result == (creation_results, {})
        load_mock.assert_called_once_with(
            profile_id=None,
            update_steam_inventory=True,
        )
        sell_mock.assert_not_called()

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
        before = make_inventory("3-C Booster Pack", [])
        after = make_inventory("3-C Booster Pack", ["new"])

        with (
            mock.patch(
                "src.inventory_utils.load_steam_inventory",
                side_effect=[before, after],
            ),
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
        assert sell_mock.call_args.kwargs["asset_ids_by_listing_hash"] == {
            "3-C Booster Pack": "new",
        }

    @staticmethod
    def test_create_then_sell_skips_ambiguous_new_assets() -> None:
        listing_hash = "1-A Booster Pack"
        before = make_inventory(listing_hash, ["old"])
        after = make_inventory(listing_hash, ["old", "new1", "new2"])
        creation_results = {listing_hash: {"purchase_result": {"success": 1}}}

        with (
            mock.patch(
                "src.inventory_utils.load_steam_inventory",
                side_effect=[before, after],
            ),
            mock.patch(
                "src.inventory_utils.create_booster_packs_for_batch",
                return_value=creation_results,
            ),
            mock.patch("src.inventory_utils.sell_booster_pack") as sell_mock,
            mock.patch("src.inventory_utils.update_and_save_next_creation_times"),
        ):
            _creation_results, sale_results = (
                inventory_utils.create_then_sell_booster_packs_for_batch(
                    {listing_hash: 23},
                )
            )

        assert sale_results == {listing_hash: None}
        sell_mock.assert_not_called()

    @staticmethod
    def test_create_then_sell_does_not_sell_an_existing_asset() -> None:
        listing_hash = "1-A Booster Pack"
        inventory = make_inventory(listing_hash, ["old"])
        creation_results = {listing_hash: {"purchase_result": {"success": 1}}}

        with (
            mock.patch(
                "src.inventory_utils.load_steam_inventory",
                side_effect=[inventory, inventory],
            ),
            mock.patch(
                "src.inventory_utils.create_booster_packs_for_batch",
                return_value=creation_results,
            ),
            mock.patch("src.inventory_utils.sell_booster_pack") as sell_mock,
            mock.patch("src.inventory_utils.update_and_save_next_creation_times"),
        ):
            _creation_results, sale_results = (
                inventory_utils.create_then_sell_booster_packs_for_batch(
                    {listing_hash: 23},
                )
            )

        assert sale_results == {listing_hash: None}
        sell_mock.assert_not_called()

    @staticmethod
    def test_create_then_sell_requires_valid_before_inventory() -> None:
        listing_hash = "1-A Booster Pack"
        after = make_inventory(listing_hash, ["new"])
        creation_results = {listing_hash: {"purchase_result": {"success": 1}}}

        with (
            mock.patch(
                "src.inventory_utils.load_steam_inventory",
                side_effect=[None, after],
            ),
            mock.patch(
                "src.inventory_utils.create_booster_packs_for_batch",
                return_value=creation_results,
            ),
            mock.patch(
                "src.inventory_utils.sell_booster_packs_for_batch",
            ) as sell_batch_mock,
            mock.patch("src.inventory_utils.update_and_save_next_creation_times"),
        ):
            _creation_results, sale_results = (
                inventory_utils.create_then_sell_booster_packs_for_batch(
                    {listing_hash: 23},
                )
            )

        assert sale_results == {listing_hash: None}
        sell_batch_mock.assert_not_called()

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
