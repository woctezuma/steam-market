import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

import responses

from src import (
    download_steam_card_exchange,
)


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

        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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

        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
