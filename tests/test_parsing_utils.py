import unittest

from src import (
    parsing_utils,
)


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
