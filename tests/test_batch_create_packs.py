import unittest
from decimal import Decimal
from unittest import mock

from src import (
    batch_create_packs,
)


class TestBatchCreatePacksMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert batch_create_packs.main(is_a_simulation=True) is True

    @staticmethod
    def test_cli_is_dry_run_by_default() -> None:
        with mock.patch(
            "src.batch_create_packs.main",
            return_value=True,
        ) as main_mock:
            assert batch_create_packs.cli([]) is True

        main_mock.assert_called_once_with(
            retrieve_listings_from_scratch=False,
            is_a_simulation=True,
            is_marketable=True,
        )


class TestBatchCreatePacksDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_manually_selected_app_ids() -> None:
        assert len(batch_create_packs.get_manually_selected_app_ids()) == 3

    @staticmethod
    def test_filter_app_ids_based_on_badge_data() -> None:
        filtered_badge_data = {
            "1286830": {"name": "B", "listing_hash": "1286830-B Booster Pack"},
            "33680": {"name": "A", "listing_hash": "33680-A Booster Pack"},
        }

        app_ids, _data = batch_create_packs.filter_app_ids_based_on_badge_data(
            ["1286830", "33680", "999"],
            filtered_badge_data=filtered_badge_data,
        )

        assert app_ids == ["33680", "1286830"]

        with mock.patch(
            "src.batch_create_packs.get_filtered_badge_data",
            return_value=filtered_badge_data,
        ) as get_data_mock:
            app_ids, _data = batch_create_packs.filter_app_ids_based_on_badge_data(
                ["1286830"],
            )

        assert app_ids == ["1286830"]
        get_data_mock.assert_called_once_with(
            retrieve_listings_from_scratch=False,
            enforced_sack_of_gems_price=None,
            minimum_allowed_sack_of_gems_price=None,
            quick_check_with_tracked_booster_packs=False,
            check_ask_price=False,
            from_javascript=True,
        )

    @staticmethod
    def test_create_packs_for_app_ids() -> None:
        filtered_badge_data = {
            "1286830": {
                "name": "A",
                "listing_hash": "1286830-A Booster Pack",
                "gem_price": Decimal("0.5"),
            },
        }

        with (
            mock.patch(
                "src.batch_create_packs.create_booster_pack",
                return_value={"purchase_result": {"success": 1}},
            ) as create_mock,
            mock.patch(
                "src.batch_create_packs.update_and_save_next_creation_times",
                return_value={"1286830": "14 Sep @ 10:48pm"},
            ),
        ):
            creation_results, next_creation_times = (
                batch_create_packs.create_packs_for_app_ids(
                    ["1286830", "999"],
                    filtered_badge_data=filtered_badge_data,
                    is_a_simulation=False,
                    verbose=True,
                )
            )

        assert creation_results == {
            "1286830-A Booster Pack": {"purchase_result": {"success": 1}}
        }
        assert next_creation_times == {"1286830": "14 Sep @ 10:48pm"}
        create_mock.assert_called_once_with(app_id="1286830", is_marketable=True)

        with mock.patch(
            "src.batch_create_packs.update_and_save_next_creation_times",
            return_value={},
        ):
            creation_results, next_creation_times = (
                batch_create_packs.create_packs_for_app_ids(
                    ["1286830"],
                    filtered_badge_data=filtered_badge_data,
                    is_a_simulation=True,
                    verbose=True,
                )
            )

        assert creation_results == {"1286830-A Booster Pack": None}
        assert next_creation_times == {}
