import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest
import responses

from src import (
    parsing_utils,
    update_booster_game_creator,
)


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

        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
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
