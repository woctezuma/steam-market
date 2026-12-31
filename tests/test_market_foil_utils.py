import contextlib
import io
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

import requests
import responses

from src import (
    market_foil_utils,
)
from src.rate_limit_utils import RateLimiter


def make_listing_details(
    app_id: str,
    item_type: int = 15,
    border_color: int = 1,
) -> dict[str, object]:
    return {
        "item_type_no": item_type,
        "goo_app_id": app_id,
        "border_color_no": border_color,
    }


def make_goo_key(
    app_id: str,
    item_type: int = 15,
    border_color: int = 1,
) -> str:
    return f"{app_id}:{item_type}:{border_color}"


class TestMarketFoilUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_get_item_type_no_for_trading_cards_default() -> None:
        assert (
            market_foil_utils.get_item_type_no_for_trading_cards(verbose=False) is None
        )

    @staticmethod
    def test_get_steam_goo_value_parameters() -> None:
        params = market_foil_utils.get_steam_goo_value_parameters(
            "753",
            item_type=15,
            border_color=1,
            verbose=False,
        )

        assert params == {"appid": "753", "item_type": 15, "border_color": 1}
        assert market_foil_utils.get_steam_goo_value_parameters(
            "753",
            item_type=15,
            verbose=False,
        ) == {"appid": "753", "item_type": 15, "border_color": None}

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
        all_goo_details = {
            make_goo_key("1"): 50,
            make_goo_key("2"): 100,
            make_goo_key("3"): None,
            make_goo_key("4"): 200,
        }

        rewarding = market_foil_utils.discard_necessarily_unrewarding_app_ids(
            all_goo_details,
            listing_hashes_with_unreliable_goo_details=["4-D"],
            sack_of_gems_price_in_euros=Decimal("0.30"),
            verbose=False,
        )

        assert rewarding == ["2"]

    @staticmethod
    def test_find_listing_hashes_with_unknown_goo_value() -> None:
        listing_hashes = ["1-A Booster Pack", "2-B Booster Pack", "3-C Booster Pack"]
        all_listing_details = {
            listing_hash: make_listing_details(listing_hash.split("-", maxsplit=1)[0])
            for listing_hash in listing_hashes
        }
        unknown = market_foil_utils.find_listing_hashes_with_unknown_goo_value(
            listing_hashes,
            ["3-C Booster Pack"],
            {make_goo_key("1"): 100},
            all_listing_details=all_listing_details,
            verbose=False,
        )

        assert unknown == ["2-B Booster Pack"]


class TestMarketFoilUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_load_and_save_all_goo_details_roundtrip() -> None:
        all_goo_details = {make_goo_key("1"): 100, make_goo_key("2"): None}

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
                {make_goo_key("1"): 100, make_goo_key("2"): None},
                file_name,
            )
            listing_hashes = [
                "1-A Booster Pack",
                "2-B Booster Pack",
                "3-C Booster Pack",
            ]
            all_listing_details = {
                listing_hash: make_listing_details(
                    listing_hash.split("-", maxsplit=1)[0]
                )
                for listing_hash in listing_hashes
            }

            filtered = market_foil_utils.filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id(
                listing_hashes,
                file_name,
                all_listing_details=all_listing_details,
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
                json={"success": 1, "goo_value": "100"},
                status=200,
            )

            assert (
                market_foil_utils.query_goo_value(
                    "753",
                    15,
                    border_color=1,
                    verbose=False,
                )
                == 100
            )

    @staticmethod
    def test_query_goo_value_http_error() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
            local_mock.add(
                responses.GET,
                market_foil_utils.get_steam_goo_value_url(),
                status=500,
            )

            assert (
                market_foil_utils.query_goo_value(
                    "753",
                    15,
                    border_color=1,
                    verbose=False,
                )
                is None
            )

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
                all_listing_details={
                    "1-A Booster Pack": make_listing_details("1", item_type=7),
                },
                verbose=False,
            )
            == 7
        )

        with mock.patch(
            "src.market_foil_utils.update_all_listing_details",
            return_value={
                "1-A Booster Pack": make_listing_details("1", item_type=9),
            },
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
        all_goo_details = {
            make_goo_key("1"): 1000,
            make_goo_key("3"): 100,
            make_goo_key("4"): None,
            make_goo_key("6"): 1000,
        }
        all_listing_details = {
            listing_hash: make_listing_details(listing_hash.split("-", maxsplit=1)[0])
            for listing_hash in all_listings
        }

        arbitrages = (
            market_foil_utils.determine_whether_an_arbitrage_might_exist_for_foil_cards(
                list(all_listings),
                all_goo_details,
                listing_hashes_with_unreliable_goo_details=["5-E Booster Pack"],
                listing_hashes_with_unknown_goo_value=["6-F Booster Pack"],
                all_listings=all_listings,
                sack_of_gems_price_in_euros=Decimal("0.40"),
                all_listing_details=all_listing_details,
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
                all_listing_details={"1-A": make_listing_details("1")},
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
                json={"success": 1, "goo_value": "100"},
                status=200,
            )

            goo_value = market_foil_utils.download_goo_value_for_app_id(
                "1",
                {"1": ["1-A"]},
                ["1-A"],
                all_listing_details={"1-A": make_listing_details("1")},
                verbose=False,
            )

        assert goo_value == 100

    @staticmethod
    def test_download_goo_value_for_app_id_honors_retry_after_and_shared_limiter() -> (
        None
    ):
        limiter = RateLimiter({"max_num_queries": 100, "cooldown": 0})
        sleep_mock = mock.Mock()
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
            local_mock.add(
                responses.GET,
                market_foil_utils.get_steam_goo_value_url(),
                status=429,
                headers={"Retry-After": "7"},
            )
            local_mock.add(
                responses.GET,
                market_foil_utils.get_steam_goo_value_url(),
                json={"success": 1, "goo_value": "100"},
                status=200,
            )

            goo_value = market_foil_utils.download_goo_value_for_app_id(
                "1",
                {"1": ["1-A"]},
                ["1-A"],
                all_listing_details={"1-A": make_listing_details("1")},
                rate_limiter=limiter,
                max_retries=1,
                retry_backoff_seconds=0.5,
                clock=lambda: 1000.0,
                sleep=sleep_mock,
                verbose=False,
            )
            call_count = len(local_mock.calls)

        assert goo_value == 100
        assert call_count == 2
        sleep_mock.assert_called_once_with(7.0)
        assert limiter.query_count == 2

    @staticmethod
    def test_download_missing_goo_details() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            goo_file = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details({make_goo_key("1"): 100}, goo_file)

            with responses.RequestsMock(
                assert_all_requests_are_fired=True,
            ) as local_mock:
                local_mock.add(
                    responses.GET,
                    market_foil_utils.get_steam_goo_value_url(),
                    json={"success": 1, "goo_value": "50"},
                    status=200,
                )

                all_goo_details = market_foil_utils.download_missing_goo_details(
                    {"1": ["1-A"], "2": ["2-B"]},
                    ["1-A", "2-B"],
                    all_listing_details={
                        "1-A": make_listing_details("1"),
                        "2-B": make_listing_details("2"),
                    },
                    goo_details_file_name_for_for_foil_cards=goo_file,
                    enforced_app_ids_to_process=["1"],
                    num_queries_between_save=1,
                    verbose=False,
                )

            assert all_goo_details == {
                make_goo_key("1"): 50,
                make_goo_key("2"): 50,
            }
            assert market_foil_utils.load_all_goo_details(goo_file, verbose=False) == {
                make_goo_key("1"): 50,
                make_goo_key("2"): 50,
            }

    @staticmethod
    def test_download_missing_goo_details_nothing_to_process() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            goo_file = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details({make_goo_key("1"): 100}, goo_file)

            all_goo_details = market_foil_utils.download_missing_goo_details(
                {"1": ["1-A"]},
                ["1-A"],
                all_listing_details={"1-A": make_listing_details("1")},
                goo_details_file_name_for_for_foil_cards=goo_file,
                verbose=False,
            )

        assert all_goo_details == {make_goo_key("1"): 100}

    @staticmethod
    def test_download_missing_goo_details_retries_none_in_order() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            goo_file = str(Path(tmp_dir) / "goo_details.json")
            market_foil_utils.save_all_goo_details({make_goo_key("1"): None}, goo_file)

            def download(app_id: str, **_kwargs: object) -> tuple[int, int, None]:
                return int(app_id) * 100, 200, None

            with (
                mock.patch(
                    "src.market_foil_utils.query_goo_value_with_retry_info",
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
                        "1-A": make_listing_details("1"),
                        "2-B": make_listing_details("2"),
                    },
                    goo_details_file_name_for_for_foil_cards=goo_file,
                    verbose=False,
                )

        assert all_goo_details == {
            make_goo_key("1"): 100,
            make_goo_key("2"): 200,
        }
        assert [call.kwargs["app_id"] for call in download_mock.call_args_list] == [
            "1",
            "2",
        ]
        sleep_mock.assert_called_once_with(0)

    @staticmethod
    def test_find_listing_hashes_with_unknown_item_type() -> None:
        unknown = market_foil_utils.find_listing_hashes_with_unknown_item_type(
            ["1-A", "2-B"],
            all_listing_details={"1-A": make_listing_details("1")},
            verbose=False,
        )

        assert unknown == ["2-B"]


def test_query_goo_value_requires_complete_metadata_before_http() -> None:
    with mock.patch("src.market_foil_utils.http_get") as get_mock:
        assert market_foil_utils.query_goo_value("753", None, border_color=1) is None
        assert market_foil_utils.query_goo_value("753", 15) is None
        assert market_foil_utils.query_goo_value("753", 15, border_color=2) is None

    get_mock.assert_not_called()


def test_query_goo_value_with_retries_fail_closed_without_retrying_invalid_results() -> (
    None
):
    limiter = RateLimiter({"max_num_queries": 100, "cooldown": 0})
    with mock.patch(
        "src.market_foil_utils.query_goo_value_with_retry_info"
    ) as query_mock:
        assert market_foil_utils.query_goo_value_with_retries(
            "1",
            None,
            border_color=1,
            rate_limiter=limiter,
        ) == (None, None, 0)
        query_mock.assert_not_called()

        query_mock.return_value = (None, 404, None)
        assert market_foil_utils.query_goo_value_with_retries(
            "1",
            15,
            border_color=1,
            rate_limiter=limiter,
            max_retries=5,
        ) == (None, 404, 1)

    assert limiter.query_count == 1


def test_query_goo_value_with_retries_recovers_from_request_exception() -> None:
    limiter = RateLimiter({"max_num_queries": 100, "cooldown": 0})
    sleep_mock = mock.Mock()
    with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
        local_mock.add(
            responses.GET,
            market_foil_utils.get_steam_goo_value_url(),
            body=requests.RequestException("temporary"),
        )
        local_mock.add(
            responses.GET,
            market_foil_utils.get_steam_goo_value_url(),
            json={"success": 1, "goo_value": "100"},
            status=200,
        )
        with mock.patch("src.market_foil_utils.get_cookie_dict", return_value={}):
            result = market_foil_utils.query_goo_value_with_retries(
                "1",
                15,
                border_color=1,
                rate_limiter=limiter,
                max_retries=1,
                retry_backoff_seconds=0.5,
                sleep=sleep_mock,
                verbose=False,
            )
        call_count = len(local_mock.calls)

    assert result == (100, 200, 2)
    assert call_count == 2
    sleep_mock.assert_called_once_with(0.5)
    assert limiter.query_count == 2


def test_query_goo_value_with_retries_exhausts_request_exceptions() -> None:
    limiter = RateLimiter({"max_num_queries": 100, "cooldown": 0})
    sleep_mock = mock.Mock()
    with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
        for message in ("first", "second"):
            local_mock.add(
                responses.GET,
                market_foil_utils.get_steam_goo_value_url(),
                body=requests.RequestException(message),
            )
        with mock.patch("src.market_foil_utils.get_cookie_dict", return_value={}):
            result = market_foil_utils.query_goo_value_with_retries(
                "1",
                15,
                border_color=1,
                rate_limiter=limiter,
                max_retries=1,
                retry_backoff_seconds=0.5,
                sleep=sleep_mock,
                verbose=False,
            )
        call_count = len(local_mock.calls)

    assert result == (None, None, 2)
    assert call_count == 2
    sleep_mock.assert_called_once_with(0.5)
    assert limiter.query_count == 2


def test_download_missing_goo_details_skips_invalid_metadata() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        goo_file = str(Path(tmp_dir) / "goo_details.json")
        with (
            mock.patch(
                "src.market_foil_utils.query_goo_value_with_retry_info"
            ) as query_mock,
            mock.patch(
                "src.market_foil_utils.get_rate_limits",
                return_value={"max_num_queries": 100, "cooldown": 0},
            ),
        ):
            result = market_foil_utils.download_missing_goo_details(
                {"1": ["1-A"], "2": ["2-B"]},
                ["1-A", "2-B"],
                all_listing_details={
                    "1-A": make_listing_details("2"),
                    "2-B": {"item_type_no": 15},
                },
                goo_details_file_name_for_for_foil_cards=goo_file,
                verbose=False,
            )

    assert result == {}
    query_mock.assert_not_called()


def test_download_missing_goo_details_uses_independent_metadata_keys() -> None:
    def fake_query(
        *,
        app_id: str,
        item_type: int,
        border_color: int,
        **_kwargs: object,
    ) -> tuple[int, int, None]:
        del app_id
        return item_type * 100 + border_color, 200, None

    with tempfile.TemporaryDirectory() as tmp_dir:
        goo_file = str(Path(tmp_dir) / "goo_details.json")
        with (
            mock.patch(
                "src.market_foil_utils.query_goo_value_with_retry_info",
                side_effect=fake_query,
            ) as query_mock,
            mock.patch(
                "src.market_foil_utils.get_rate_limits",
                return_value={"max_num_queries": 100, "cooldown": 0},
            ),
        ):
            result = market_foil_utils.download_missing_goo_details(
                {"1": ["1-A", "1-B"], "2": ["2-C"]},
                ["1-A", "1-B", "2-C"],
                all_listing_details={
                    "1-A": make_listing_details("1", item_type=15, border_color=1),
                    "1-B": make_listing_details("1", item_type=16, border_color=1),
                    "2-C": make_listing_details("2", item_type=15, border_color=0),
                },
                goo_details_file_name_for_for_foil_cards=goo_file,
                verbose=False,
            )

    assert result == {
        make_goo_key("1", item_type=15, border_color=1): 1501,
        make_goo_key("1", item_type=16, border_color=1): 1601,
        make_goo_key("2", item_type=15, border_color=0): 1500,
    }
    assert query_mock.call_count == 3
    assert [call.kwargs["border_color"] for call in query_mock.call_args_list] == [
        1,
        1,
        0,
    ]


def test_legacy_app_only_cache_is_not_used_for_arbitrage() -> None:
    listing_hash = "1-A"
    result = (
        market_foil_utils.determine_whether_an_arbitrage_might_exist_for_foil_cards(
            [listing_hash],
            {"1": 1000},
            all_listings={listing_hash: {"sell_price": 10}},
            sack_of_gems_price_in_euros=Decimal("0.40"),
            all_listing_details={listing_hash: make_listing_details("1")},
            verbose=False,
        )
    )

    assert result == {}


def test_download_goo_value_for_app_id_rejects_conflicting_metadata() -> None:
    with mock.patch("src.market_foil_utils.query_goo_value_with_retries") as query_mock:
        result = market_foil_utils.download_goo_value_for_app_id(
            "1",
            {"1": ["1-A", "1-B"]},
            ["1-A", "1-B"],
            all_listing_details={
                "1-A": make_listing_details("1", item_type=15),
                "1-B": make_listing_details("1", item_type=16),
            },
            verbose=False,
        )

    assert result is None
    query_mock.assert_not_called()


def test_listing_details_fallback_and_verbose_item_type() -> None:
    assert market_foil_utils.get_goo_value_metadata_for_listing("1-A") is None

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        assert (
            market_foil_utils.get_item_type_no_for_trading_cards(
                "1-A",
                {"1-A": make_listing_details("1")},
                verbose=True,
            )
            == 15
        )
    assert "Retrieving item type 15" in buffer.getvalue()


def test_goo_parameters_validate_listing_metadata_and_mismatches() -> None:
    details = {"1-A": make_listing_details("1", item_type=15, border_color=1)}

    assert market_foil_utils.get_steam_goo_value_parameters(
        "1",
        listing_hash="1-A",
        all_listing_details=details,
        verbose=False,
    ) == {"appid": "1", "item_type": 15, "border_color": 1}
    assert market_foil_utils.get_steam_goo_value_parameters(
        "2",
        listing_hash="1-A",
        all_listing_details=details,
        verbose=False,
    ) == {"appid": "2", "item_type": None, "border_color": None}
    assert market_foil_utils.get_steam_goo_value_parameters(
        "1",
        item_type=16,
        listing_hash="1-A",
        all_listing_details=details,
        verbose=False,
    ) == {"appid": "1", "item_type": None, "border_color": None}
    assert market_foil_utils.get_steam_goo_value_parameters(
        "1",
        border_color=0,
        listing_hash="1-A",
        all_listing_details=details,
        verbose=False,
    ) == {"appid": "1", "item_type": None, "border_color": None}

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        assert market_foil_utils.get_steam_goo_value_parameters(
            "1",
            listing_hash="2-B",
            all_listing_details=details,
            verbose=True,
        ) == {"appid": "1", "item_type": None, "border_color": None}
    assert "Validated goo metadata not found" in buffer.getvalue()


def test_query_goo_value_handles_json_errors_and_verbose_output() -> None:
    response = mock.Mock(ok=True)
    response.json.side_effect = ValueError("invalid JSON")
    with (
        mock.patch("src.market_foil_utils.get_cookie_dict", return_value={}),
        mock.patch(
            "src.market_foil_utils.update_cookie_from_response",
            return_value={},
        ),
        mock.patch("src.market_foil_utils.http_get", return_value=response),
    ):
        assert (
            market_foil_utils.query_goo_value(
                "753",
                15,
                border_color=1,
                verbose=False,
            )
            is None
        )

    response = mock.Mock(ok=True)
    response.json.return_value = {"success": 1, "goo_value": "100"}
    buffer = io.StringIO()
    with (
        mock.patch("src.market_foil_utils.get_cookie_dict", return_value={}),
        mock.patch(
            "src.market_foil_utils.update_cookie_from_response",
            return_value={},
        ),
        mock.patch("src.market_foil_utils.http_get", return_value=response),
        contextlib.redirect_stdout(buffer),
    ):
        assert (
            market_foil_utils.query_goo_value(
                "753",
                15,
                border_color=1,
                verbose=True,
            )
            == 100
        )
    assert "Border color: 1" in buffer.getvalue()


def test_load_goo_details_rejects_non_dict_cache() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        file_name = Path(tmp_dir) / "goo_details.json"
        file_name.write_text("[]", encoding="utf-8")

        assert (
            market_foil_utils.load_all_goo_details(str(file_name), verbose=False) == {}
        )


def test_invalid_listing_does_not_suppress_valid_listing_for_same_app() -> None:
    valid_listing = "1-A"
    invalid_listing = "1-B"
    listing_hashes = [valid_listing, invalid_listing]
    all_listing_details = {
        valid_listing: make_listing_details("1"),
        invalid_listing: {"item_type_no": 15},
    }
    unreliable = market_foil_utils.find_listing_hashes_with_unknown_item_type(
        listing_hashes,
        all_listing_details=all_listing_details,
        verbose=False,
    )
    assert unreliable == [invalid_listing]

    all_goo_details = {make_goo_key("1"): 1000}
    unknown = market_foil_utils.find_listing_hashes_with_unknown_goo_value(
        listing_hashes,
        unreliable,
        all_goo_details,
        all_listing_details=all_listing_details,
        verbose=False,
    )
    assert unknown == []

    arbitrages = (
        market_foil_utils.determine_whether_an_arbitrage_might_exist_for_foil_cards(
            listing_hashes,
            all_goo_details,
            listing_hashes_with_unreliable_goo_details=unreliable,
            listing_hashes_with_unknown_goo_value=unknown,
            all_listings={
                valid_listing: {"sell_price": 10},
                invalid_listing: {"sell_price": 10},
            },
            sack_of_gems_price_in_euros=Decimal("0.40"),
            all_listing_details=all_listing_details,
            verbose=False,
        )
    )
    assert set(arbitrages) == {valid_listing}


def test_duplicate_composite_metadata_keys_cause_one_goo_query() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        goo_file = str(Path(tmp_dir) / "goo_details.json")
        with (
            mock.patch(
                "src.market_foil_utils.query_goo_value_with_retry_info",
                return_value=(100, 200, None),
            ) as query_mock,
            mock.patch(
                "src.market_foil_utils.get_rate_limits",
                return_value={"max_num_queries": 100, "cooldown": 0},
            ),
        ):
            result = market_foil_utils.download_missing_goo_details(
                {"1": ["1-A", "1-B"]},
                ["1-A", "1-B"],
                all_listing_details={
                    "1-A": make_listing_details("1"),
                    "1-B": make_listing_details("1"),
                },
                goo_details_file_name_for_for_foil_cards=goo_file,
                verbose=False,
            )

    assert result == {make_goo_key("1"): 100}
    query_mock.assert_called_once()


def test_force_refresh_requeries_valid_cached_goo_values() -> None:
    listing_hash = "1-A"
    details = {listing_hash: make_listing_details("1")}
    with tempfile.TemporaryDirectory() as tmp_dir:
        goo_file = str(Path(tmp_dir) / "goo_details.json")
        market_foil_utils.save_all_goo_details({make_goo_key("1"): 100}, goo_file)

        assert (
            market_foil_utils.filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id(
                [listing_hash],
                goo_file,
                all_listing_details=details,
                verbose=False,
            )
            == []
        )
        assert (
            market_foil_utils.filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id(
                [listing_hash],
                goo_file,
                all_listing_details=details,
                force_refresh=True,
                verbose=False,
            )
            == [listing_hash]
        )

        with (
            mock.patch(
                "src.market_foil_utils.query_goo_value_with_retry_info",
                return_value=(200, 200, None),
            ) as query_mock,
            mock.patch(
                "src.market_foil_utils.get_rate_limits",
                return_value={"max_num_queries": 100, "cooldown": 0},
            ),
        ):
            cached = market_foil_utils.download_missing_goo_details(
                {"1": [listing_hash]},
                [listing_hash],
                all_listing_details=details,
                goo_details_file_name_for_for_foil_cards=goo_file,
                verbose=False,
            )
            query_mock.assert_not_called()
            refreshed = market_foil_utils.download_missing_goo_details(
                {"1": [listing_hash]},
                [listing_hash],
                all_listing_details=details,
                goo_details_file_name_for_for_foil_cards=goo_file,
                force_refresh=True,
                verbose=False,
            )

    assert cached == {make_goo_key("1"): 100}
    assert refreshed == {make_goo_key("1"): 200}
    query_mock.assert_called_once()


def test_failed_refresh_preserves_value_and_marks_it_unusable() -> None:
    listing_hash = "1-A"
    cache_key = make_goo_key("1")
    details = {listing_hash: make_listing_details("1")}
    with tempfile.TemporaryDirectory() as tmp_dir:
        goo_file = str(Path(tmp_dir) / "goo_details.json")
        market_foil_utils.save_goo_cache_with_freshness(
            {cache_key: 100},
            {cache_key: 10.0},
            goo_file,
        )
        failures: set[str] = set()
        sleep_mock = mock.Mock()
        output = io.StringIO()
        with (
            mock.patch(
                "src.market_foil_utils.query_goo_value_with_retry_info",
                return_value=(None, 500, None),
            ) as query_mock,
            mock.patch(
                "src.market_foil_utils.get_rate_limits",
                return_value={"max_num_queries": 100, "cooldown": 0},
            ),
        ):
            with contextlib.redirect_stdout(output):
                result = market_foil_utils.download_missing_goo_details(
                    {"1": [listing_hash]},
                    [listing_hash],
                    all_listing_details=details,
                    goo_details_file_name_for_for_foil_cards=goo_file,
                    cache_ttl_seconds=10,
                    clock=lambda: 100.0,
                    max_retries=1,
                    retry_backoff_seconds=0.5,
                    sleep=sleep_mock,
                    refresh_failures=failures,
                    verbose=False,
                )

            assert result == {cache_key: 100}
            assert failures == {cache_key}
            assert sleep_mock.call_args_list == [mock.call(0.5)]
            failure_output = output.getvalue()
            assert "status 500" in failure_output
            assert "attempts 2" in failure_output
            assert "keeping previous data" in failure_output
            assert market_foil_utils.load_goo_cache_with_freshness(
                goo_file,
                verbose=False,
            ) == ({cache_key: 100}, {cache_key: 10.0})

            unknown = market_foil_utils.find_listing_hashes_with_unknown_goo_value(
                [listing_hash],
                [],
                result,
                all_listing_details=details,
                unusable_goo_cache_keys=failures,
                verbose=False,
            )
            assert unknown == [listing_hash]
            assert (
                market_foil_utils.determine_whether_an_arbitrage_might_exist_for_foil_cards(
                    [listing_hash],
                    result,
                    all_listings={listing_hash: {"sell_price": 10}},
                    sack_of_gems_price_in_euros=Decimal("0.40"),
                    all_listing_details=details,
                    unusable_goo_cache_keys=failures,
                    verbose=False,
                )
                == {}
            )

            query_mock.return_value = (200, 200, None)
            recovered = market_foil_utils.download_missing_goo_details(
                {"1": [listing_hash]},
                [listing_hash],
                all_listing_details=details,
                goo_details_file_name_for_for_foil_cards=goo_file,
                cache_ttl_seconds=10,
                clock=lambda: 100.0,
                max_retries=1,
                sleep=sleep_mock,
                refresh_failures=failures,
                verbose=False,
            )

        assert recovered == {cache_key: 200}
        assert failures == set()
        assert market_foil_utils.load_goo_cache_with_freshness(
            goo_file,
            verbose=False,
        ) == ({cache_key: 200}, {cache_key: 100.0})


def test_failed_initial_goo_query_reports_no_previous_value() -> None:
    listing_hash = "1-A"
    cache_key = make_goo_key("1")
    details = {listing_hash: make_listing_details("1")}
    with tempfile.TemporaryDirectory() as tmp_dir:
        goo_file = str(Path(tmp_dir) / "goo_details.json")
        failures: set[str] = set()
        output = io.StringIO()
        with (
            mock.patch(
                "src.market_foil_utils.query_goo_value_with_retry_info",
                return_value=(None, 404, None),
            ),
            mock.patch(
                "src.market_foil_utils.get_rate_limits",
                return_value={"max_num_queries": 100, "cooldown": 0},
            ),
            contextlib.redirect_stdout(output),
        ):
            result = market_foil_utils.download_missing_goo_details(
                {"1": [listing_hash]},
                [listing_hash],
                all_listing_details=details,
                goo_details_file_name_for_for_foil_cards=goo_file,
                max_retries=0,
                refresh_failures=failures,
                verbose=False,
            )

        assert result == {cache_key: None}
        assert failures == {cache_key}
        failure_output = output.getvalue()
        assert "status 404" in failure_output
        assert "attempts 1" in failure_output
        assert "no previous value available" in failure_output
        assert "keeping previous data" not in failure_output
        assert market_foil_utils.load_goo_cache_with_freshness(
            goo_file,
            verbose=False,
        ) == ({cache_key: None}, {})


def test_goo_cache_ttl_reuses_fresh_entries_and_expires_old_entries() -> None:
    listing_hash = "1-A"
    cache_key = make_goo_key("1")
    details = {listing_hash: make_listing_details("1")}
    with tempfile.TemporaryDirectory() as tmp_dir:
        goo_file = str(Path(tmp_dir) / "goo_details.json")
        market_foil_utils.save_goo_cache_with_freshness(
            {cache_key: 100},
            {cache_key: 10.0},
            goo_file,
        )
        assert (
            market_foil_utils.filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id(
                [listing_hash],
                goo_file,
                all_listing_details=details,
                cache_ttl_seconds=50,
                clock=lambda: 20.0,
                verbose=False,
            )
            == []
        )
        assert (
            market_foil_utils.filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id(
                [listing_hash],
                goo_file,
                all_listing_details=details,
                cache_ttl_seconds=50,
                clock=lambda: 100.0,
                verbose=False,
            )
            == [listing_hash]
        )
