import tempfile
import unittest
from pathlib import Path
from unittest import mock

import responses

from src import (
    free_games_with_trading_cards,
)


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


class TestFreeGamesWithTradingCardsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_user_data_url() -> None:
        assert (
            free_games_with_trading_cards.get_user_data_url()
            == "https://store.steampowered.com/dynamicstore/userdata/"
        )

    @staticmethod
    def test_download_user_data() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
            local_mock.add(
                responses.GET,
                free_games_with_trading_cards.get_user_data_url(),
                json={"rgOwnedApps": [1, 2]},
                status=200,
            )

            assert free_games_with_trading_cards.download_user_data() == {
                "rgOwnedApps": [1, 2],
            }

        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
