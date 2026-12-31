import contextlib
import io
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

import responses

from src import (
    market_foil_utils,
)


class TestMarketFoilUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_get_border_color_no_for_trading_cards() -> None:
        assert (
            market_foil_utils.get_border_color_no_for_trading_cards(is_foil=True) == 1
        )
        assert (
            market_foil_utils.get_border_color_no_for_trading_cards(is_foil=False) == 0
        )
        assert market_foil_utils.get_border_color_no_for_trading_cards() == 0

    @staticmethod
    def test_get_item_type_no_for_trading_cards_default() -> None:
        assert market_foil_utils.get_item_type_no_for_trading_cards(verbose=False) == 2

    @staticmethod
    def test_get_steam_goo_value_parameters() -> None:
        params = market_foil_utils.get_steam_goo_value_parameters(
            "753",
            item_type=15,
            is_foil=True,
            verbose=False,
        )

        assert params == {"appid": "753", "item_type": 15, "border_color": 1}

    @staticmethod
    def test_group_listing_hashes_by_app_id() -> None:
        all_listings: dict[str, dict] = {"290970-A": {}, "290970-B": {}, "440-C": {}}

        groups = market_foil_utils.group_listing_hashes_by_app_id(
            all_listings,
            verbose=False,
        )

        assert groups == {"290970": ["290970-A", "290970-B"], "440": ["440-C"]}

    @staticmethod
    def test_find_cheapest_listing_hashes() -> None:
        all_listings = {
            "1-A": {"sell_price": 100, "sell_listings": 5},
            "1-B": {"sell_price": 100, "sell_listings": 10},
            "1-C": {"sell_price": 50, "sell_listings": 1},
            "2-D": {"sell_price": 200, "sell_listings": 3},
        }

        cheapest = market_foil_utils.find_cheapest_listing_hashes(
            all_listings,
            {"1": ["1-A", "1-B", "1-C"], "2": ["2-D"]},
        )

        assert set(cheapest) == {"1-C", "2-D"}

        cheapest = market_foil_utils.find_cheapest_listing_hashes(
            all_listings,
            {"1": ["1-A", "1-B"]},
        )

        assert cheapest == ["1-B"]

    @staticmethod
    def test_find_representative_listing_hashes() -> None:
        groups = {"1": ["1-B", "1-A"], "2": ["2-C"]}

        assert market_foil_utils.find_representative_listing_hashes(groups) == [
            "1-A",
            "2-C",
        ]
        assert market_foil_utils.find_representative_listing_hashes(
            groups,
            {"1": ["1-B"]},
        ) == ["1-B", "2-C"]

    @staticmethod
    def test_find_eligible_listing_hashes() -> None:
        all_listings = {
            "1-A": {"sell_listings": 1, "sell_price": 100},
            "1-B": {"sell_listings": 0, "sell_price": 100},
            "1-C": {"sell_listings": 1, "sell_price": 0},
        }

        assert market_foil_utils.find_eligible_listing_hashes(all_listings) == ["1-A"]

    @staticmethod
    def test_filter_listings_with_arbitrary_price_threshold() -> None:
        all_listings = {"1-A": {"sell_price": 50}, "1-B": {"sell_price": 150}}
        listing_hashes = ["1-A", "1-B"]

        assert (
            market_foil_utils.filter_listings_with_arbitrary_price_threshold(
                all_listings,
                listing_hashes,
                verbose=False,
            )
            == listing_hashes
        )
        assert market_foil_utils.filter_listings_with_arbitrary_price_threshold(
            all_listings,
            listing_hashes,
            Decimal(100),
            verbose=False,
        ) == ["1-A"]

    @staticmethod
    def test_safe_read_from_dict() -> None:
        dico = {"1": 100, "2": None}

        assert market_foil_utils.safe_read_from_dict(dico, 1) == 100
        assert market_foil_utils.safe_read_from_dict(dico, "2") is None
        assert market_foil_utils.safe_read_from_dict(dico, 3) is None

    @staticmethod
    def test_compute_unrewarding_threshold_in_gems() -> None:
        threshold = market_foil_utils.compute_unrewarding_threshold_in_gems(
            Decimal("0.30"),
            verbose=False,
        )

        assert threshold == Decimal(100)

    @staticmethod
    def test_discard_necessarily_unrewarding_app_ids() -> None:
        all_goo_details = {"1": 50, "2": 100, "3": None, "4": 200}

        rewarding = market_foil_utils.discard_necessarily_unrewarding_app_ids(
            all_goo_details,
            app_ids_with_unreliable_goo_details=["4"],
            sack_of_gems_price_in_euros=Decimal("0.30"),
            verbose=False,
        )

        assert rewarding == ["2"]

    @staticmethod
    def test_find_listing_hashes_with_unknown_goo_value() -> None:
        unknown = market_foil_utils.find_listing_hashes_with_unknown_goo_value(
            ["1-A Booster Pack", "2-B Booster Pack", "3-C Booster Pack"],
            ["3"],
            {"1": 100},
            verbose=False,
        )

        assert unknown == ["2"]


class TestMarketFoilUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_load_and_save_all_goo_details_roundtrip() -> None:
        all_goo_details = {"1": 100, "2": None}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "goo_details.json")

            assert (
                market_foil_utils.load_all_goo_details(file_name, verbose=False) == {}
            )

            market_foil_utils.save_all_goo_details(all_goo_details, file_name)

            assert (
                market_foil_utils.load_all_goo_details(file_name, verbose=False)
                == all_goo_details
            )

    @staticmethod
    def test_filter_out_listing_hashes_if_goo_details_are_already_known() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details(
                {"1": 100, "2": None},
                file_name,
            )

            filtered = market_foil_utils.filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id(
                ["1-A Booster Pack", "2-B Booster Pack", "3-C Booster Pack"],
                file_name,
                verbose=False,
            )

        assert filtered == ["2-B Booster Pack", "3-C Booster Pack"]

    @staticmethod
    def test_propagate_filter_to_representative_listing_hashes() -> None:
        assert market_foil_utils.propagate_filter_to_representative_listing_hashes(
            ["1-B Booster Pack", "2-C Booster Pack"],
            ["1-A Booster Pack"],
        ) == ["1-B Booster Pack"]

    @staticmethod
    def test_query_goo_value() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
            local_mock.add(
                responses.GET,
                market_foil_utils.get_steam_goo_value_url(),
                json={"goo_value": 100},
                status=200,
            )

            assert market_foil_utils.query_goo_value("753", 15, verbose=False) == 100

    @staticmethod
    def test_query_goo_value_http_error() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
            local_mock.add(
                responses.GET,
                market_foil_utils.get_steam_goo_value_url(),
                status=500,
            )

            assert market_foil_utils.query_goo_value("753", 15, verbose=False) is None

    @staticmethod
    def test_get_listings_for_foil_cards() -> None:
        all_listings = market_foil_utils.get_listings_for_foil_cards(
            retrieve_listings_from_scratch=False,
            verbose=False,
        )

        assert all_listings

        with mock.patch(
            "src.market_foil_utils.update_all_listings_for_foil_cards",
        ) as update_mock:
            market_foil_utils.get_listings_for_foil_cards(
                retrieve_listings_from_scratch=True,
                verbose=False,
            )

        update_mock.assert_called_once_with(start_index=0)

    @staticmethod
    def test_get_item_type_no_for_trading_cards_with_listing_details() -> None:
        assert (
            market_foil_utils.get_item_type_no_for_trading_cards(
                listing_hash="1-A Booster Pack",
                all_listing_details={"1-A Booster Pack": {"item_type_no": 7}},
                verbose=False,
            )
            == 7
        )

        with mock.patch(
            "src.market_foil_utils.update_all_listing_details",
            return_value={"1-A Booster Pack": {"item_type_no": 9}},
        ) as update_mock:
            assert (
                market_foil_utils.get_item_type_no_for_trading_cards(
                    listing_hash="1-A Booster Pack",
                    all_listing_details={},
                    verbose=False,
                )
                == 9
            )

        update_mock.assert_called_once()

    @staticmethod
    def test_determine_whether_an_arbitrage_might_exist_for_foil_cards() -> None:
        all_listings = {
            "1-A Booster Pack": {"sell_price": 10},
            "2-B Booster Pack": {"sell_price": 0},
            "3-C Booster Pack": {"sell_price": 10},
            "4-D Booster Pack": {"sell_price": 10},
            "5-E Booster Pack": {"sell_price": 10},
            "6-F Booster Pack": {"sell_price": 10},
        }
        all_goo_details = {"1": 1000, "3": 100, "4": None, "6": 1000}

        arbitrages = (
            market_foil_utils.determine_whether_an_arbitrage_might_exist_for_foil_cards(
                list(all_listings),
                all_goo_details,
                app_ids_with_unreliable_goo_details=["5"],
                app_ids_with_unknown_goo_value=["6"],
                all_listings=all_listings,
                sack_of_gems_price_in_euros=Decimal("0.40"),
                verbose=False,
            )
        )

        assert set(arbitrages) == {"1-A Booster Pack"}
        assert arbitrages["1-A Booster Pack"]["profit"] == Decimal("0.30")
        assert arbitrages["1-A Booster Pack"]["ask"] == Decimal("0.1")
        assert arbitrages["1-A Booster Pack"]["goo_amount"] == 1000
        assert arbitrages["1-A Booster Pack"]["goo_value"] == Decimal("0.4")

    @staticmethod
    def test_print_arbitrages_for_foil_cards() -> None:
        arbitrages: dict[str, dict[str, Decimal | int]] = {
            "1-A Booster Pack": {
                "profit": Decimal("0.30"),
                "ask": Decimal("0.1"),
                "goo_amount": 1000,
                "goo_value": Decimal("0.4"),
            },
            "2-B Booster Pack": {
                "profit": Decimal("0.10"),
                "ask": Decimal("0.2"),
                "goo_amount": 100,
                "goo_value": Decimal("0.3"),
            },
        }

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            market_foil_utils.print_arbitrages_for_foil_cards(
                arbitrages,
                use_numbered_bullet_points=True,
            )

        output = buffer.getvalue()
        assert "# Results for arbitrages with foil cards" in output
        assert "1.   Profit: 0.30" in output
        assert output.index("1-A Booster Pack") < output.index("2-B Booster Pack")
        assert "%20" in output

    @staticmethod
    def test_find_representative_listing_hash_for_app_id() -> None:
        groups_by_app_id = {"1": ["1-B", "1-A"], "2": ["2-C"]}

        assert (
            market_foil_utils.find_representative_listing_hash_for_app_id(
                "1",
                groups_by_app_id,
            )
            == "1-A"
        )
        assert (
            market_foil_utils.find_representative_listing_hash_for_app_id(
                "1",
                groups_by_app_id,
                listing_candidates=["1-A", "1-B"],
                dictionary_of_representative_listing_hashes={"1": ["1-B"]},
            )
            == "1-B"
        )
        assert (
            market_foil_utils.find_representative_listing_hash_for_app_id(
                "2",
                groups_by_app_id,
                listing_candidates=["1-A"],
            )
            == ""
        )

    @staticmethod
    def test_find_item_type_for_app_id() -> None:
        groups_by_app_id = {"1": ["1-A"]}

        assert (
            market_foil_utils.find_item_type_for_app_id(
                "1",
                groups_by_app_id,
                ["1-A"],
                all_listing_details={"1-A": {"item_type_no": 15}},
            )
            == 15
        )
        assert (
            market_foil_utils.find_item_type_for_app_id(
                "1",
                groups_by_app_id,
                ["1-A"],
                all_listing_details={},
            )
            is None
        )

    @staticmethod
    def test_build_dictionary_of_representative_listing_hashes() -> None:
        all_listing_details = {
            "1-A": {"item_type_no": 2},
            "1-B": {"item_type_no": 3},
            "1-C": {"other": 1},
            "2-D": {"item_type_no": 5},
        }

        assert market_foil_utils.build_dictionary_of_representative_listing_hashes(
            all_listing_details,
        ) == {"1": ["1-A", "1-B"], "2": ["2-D"]}

    @staticmethod
    def test_download_goo_value_for_app_id() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
            local_mock.add(
                responses.GET,
                market_foil_utils.get_steam_goo_value_url(),
                json={"goo_value": 100},
                status=200,
            )

            goo_value = market_foil_utils.download_goo_value_for_app_id(
                "1",
                {"1": ["1-A"]},
                ["1-A"],
                all_listing_details={"1-A": {"item_type_no": 15}},
                verbose=False,
            )

        assert goo_value == 100

    @staticmethod
    def test_download_missing_goo_details() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            goo_file = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details({"1": 100}, goo_file)

            with responses.RequestsMock(
                assert_all_requests_are_fired=True,
            ) as local_mock:
                local_mock.add(
                    responses.GET,
                    market_foil_utils.get_steam_goo_value_url(),
                    json={"goo_value": 50},
                    status=200,
                )

                all_goo_details = market_foil_utils.download_missing_goo_details(
                    {"1": ["1-A"], "2": ["2-B"]},
                    ["1-A", "2-B"],
                    all_listing_details={
                        "1-A": {"item_type_no": 15},
                        "2-B": {"item_type_no": 15},
                    },
                    goo_details_file_name_for_for_foil_cards=goo_file,
                    enforced_app_ids_to_process=["1"],
                    num_queries_between_save=1,
                    verbose=False,
                )

            assert all_goo_details == {"1": 50, "2": 50}
            assert market_foil_utils.load_all_goo_details(goo_file, verbose=False) == {
                "1": 50,
                "2": 50,
            }

    @staticmethod
    def test_download_missing_goo_details_nothing_to_process() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            goo_file = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details({"1": 100}, goo_file)

            all_goo_details = market_foil_utils.download_missing_goo_details(
                {"1": ["1-A"]},
                ["1-A"],
                all_listing_details={"1-A": {"item_type_no": 15}},
                goo_details_file_name_for_for_foil_cards=goo_file,
                verbose=False,
            )

        assert all_goo_details == {"1": 100}

    @staticmethod
    def test_download_missing_goo_details_retries_none_in_order() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            goo_file = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details({"1": None}, goo_file)

            def download(app_id: str, **_kwargs: object) -> int:
                return int(app_id) * 100

            with (
                mock.patch(
                    "src.market_foil_utils.download_goo_value_for_app_id",
                    side_effect=download,
                ) as download_mock,
                mock.patch(
                    "src.market_foil_utils.get_rate_limits",
                    return_value={"max_num_queries": 1, "cooldown": 0},
                ),
                mock.patch("src.rate_limit_utils.time.sleep") as sleep_mock,
            ):
                all_goo_details = market_foil_utils.download_missing_goo_details(
                    {"2": ["2-B"], "1": ["1-A"]},
                    ["1-A", "2-B"],
                    all_listing_details={
                        "1-A": {"item_type_no": 15},
                        "2-B": {"item_type_no": 15},
                    },
                    goo_details_file_name_for_for_foil_cards=goo_file,
                    verbose=False,
                )

        assert all_goo_details == {"1": 100, "2": 200}
        assert [call.kwargs["app_id"] for call in download_mock.call_args_list] == [
            "1",
            "2",
        ]
        sleep_mock.assert_called_once_with(0)

    @staticmethod
    def test_find_app_ids_with_unknown_item_type_for_their_representatives() -> None:
        unknown = market_foil_utils.find_app_ids_with_unknown_item_type_for_their_representatives(
            {"1": ["1-A"], "2": ["2-B"]},
            ["1-A", "2-B"],
            all_listing_details={"1-A": {"item_type_no": 15}},
            verbose=False,
        )

        assert unknown == ["2"]

    @staticmethod
    def test_try_again_to_download_item_type() -> None:
        with mock.patch(
            "src.market_foil_utils.update_all_listing_details",
        ) as update_mock:
            market_foil_utils.try_again_to_download_item_type(
                ["1"],
                ["1-A Booster Pack", "2-B Booster Pack"],
                "listing_details.json",
            )

        update_mock.assert_called_once_with(
            listing_hashes=["1-A Booster Pack"],
            listing_details_output_file_name="listing_details.json",
        )

    @staticmethod
    def test_try_again_to_download_goo_value() -> None:
        with mock.patch(
            "src.market_foil_utils.download_missing_goo_details",
        ) as download_mock:
            market_foil_utils.try_again_to_download_goo_value(
                ["1", "3"],
                ["1-A Booster Pack", "2-B Booster Pack"],
                {"1": ["1-A Booster Pack"]},
            )

        download_mock.assert_called_once_with(
            groups_by_app_id={"1": ["1-A Booster Pack"]},
            listing_candidates=["1-A Booster Pack", "2-B Booster Pack"],
            enforced_app_ids_to_process=["1"],
        )
