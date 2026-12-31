import contextlib
import io
import tempfile
import unittest
from pathlib import Path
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
