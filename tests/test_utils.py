import json
import unittest

import pytest

from src import (
    utils,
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


class TestUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_remaining_file_name_helpers() -> None:
        assert utils.get_listing_details_output_file_name().endswith(
            "listing_details.json",
        )
        assert utils.get_listing_details_output_file_name_for_profile_backgrounds().endswith(
            "listing_details_for_profile_backgrounds.json",
        )
        assert utils.get_listing_details_output_file_name_for_emoticons().endswith(
            "listing_details_for_emoticons.json",
        )
        assert utils.get_listing_details_output_file_name_for_foil_cards().endswith(
            "listing_details_for_foil_cards.json",
        )
        assert utils.get_listing_output_file_name_for_profile_backgrounds().endswith(
            "listings_for_profile_backgrounds.json",
        )
        assert utils.get_market_order_file_name_for_profile_backgrounds().endswith(
            "market_orders_for_profile_backgrounds.json",
        )
        assert utils.get_market_order_file_name_for_emoticons().endswith(
            "market_orders_for_emoticons.json",
        )
