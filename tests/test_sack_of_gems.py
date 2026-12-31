import tempfile
import unittest
from decimal import Decimal
from http import HTTPStatus
from pathlib import Path
from unittest import mock

import pytest

from src import (
    json_utils,
    sack_of_gems,
)
from src.exceptions import (
    UnexpectedResponseError,
)


class TestSackOfGemsMethods(unittest.TestCase):
    @staticmethod
    def test_download_sack_of_gems_price() -> None:
        sack_of_gems_price = sack_of_gems.download_sack_of_gems_price()

        assert sack_of_gems_price > 0

    @staticmethod
    def test_load_sack_of_gems_price() -> None:
        sack_of_gems_price = sack_of_gems.load_sack_of_gems_price()

        assert sack_of_gems_price > 0


class TestSackOfGemsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_download_sack_of_gems_price() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "listing_sack_of_gems.json")

            with (
                mock.patch(
                    "src.sack_of_gems.get_listing_details",
                    return_value=({"753-Sack of Gems": {}}, HTTPStatus.OK),
                ),
                mock.patch(
                    "src.sack_of_gems.download_market_order_data",
                    return_value=(
                        Decimal("0.2"),
                        Decimal("0.4"),
                        100,
                        10,
                        "etag",
                    ),
                ),
            ):
                price = sack_of_gems.download_sack_of_gems_price(
                    file_name,
                    verbose=False,
                )

            assert price == Decimal("0.4")

            saved = json_utils.load_json(file_name)
            assert saved["753-Sack of Gems"]["ask"] == Decimal("0.4")
            assert saved["753-Sack of Gems"]["bid_volume"] == 100

    @staticmethod
    def test_download_sack_of_gems_price_http_error() -> None:
        with (
            mock.patch(
                "src.sack_of_gems.get_listing_details",
                return_value=({}, HTTPStatus.INTERNAL_SERVER_ERROR),
            ),
            pytest.raises(UnexpectedResponseError, match="Could not download"),
        ):
            sack_of_gems.download_sack_of_gems_price(verbose=False)

    @staticmethod
    def test_load_sack_of_gems_price_from_scratch() -> None:
        with mock.patch(
            "src.sack_of_gems.download_sack_of_gems_price",
            return_value=Decimal("0.40"),
        ) as download_mock:
            price = sack_of_gems.load_sack_of_gems_price(
                retrieve_gem_price_from_scratch=True,
                verbose=False,
            )

        assert price == Decimal("0.40")
        download_mock.assert_called_once()

    @staticmethod
    def test_load_sack_of_gems_price_missing_file_falls_back_to_download() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing_file = str(Path(tmp_dir) / "missing.json")

            with mock.patch(
                "src.sack_of_gems.download_sack_of_gems_price",
                return_value=Decimal("0.40"),
            ) as download_mock:
                price = sack_of_gems.load_sack_of_gems_price(
                    verbose=False,
                    sack_of_gems_listing_file_name=missing_file,
                )

        assert price == Decimal("0.40")
        download_mock.assert_called_once()

    @staticmethod
    def test_get_gem_price() -> None:
        assert sack_of_gems.get_gem_price(
            enforced_sack_of_gems_price=Decimal("0.40"),
            verbose=False,
        ) == Decimal("0.0004")

        assert sack_of_gems.get_gem_price(
            enforced_sack_of_gems_price=Decimal("0.40"),
            minimum_allowed_sack_of_gems_price=Decimal("0.50"),
            verbose=False,
        ) == Decimal("0.0005")

        assert sack_of_gems.get_gem_price(verbose=False) > 0

    @staticmethod
    def test_print_gem_price_reminder() -> None:
        with mock.patch("src.sack_of_gems.get_gem_price") as gem_price_mock:
            sack_of_gems.print_gem_price_reminder(
                enforced_sack_of_gems_price=Decimal("0.40"),
            )

            assert (
                gem_price_mock.call_args.kwargs["retrieve_gem_price_from_scratch"]
                is False
            )

            sack_of_gems.print_gem_price_reminder()

            assert (
                gem_price_mock.call_args.kwargs["retrieve_gem_price_from_scratch"]
                is True
            )

            sack_of_gems.print_gem_price_reminder(
                retrieve_gem_price_from_scratch=True,
            )

            assert (
                gem_price_mock.call_args.kwargs["retrieve_gem_price_from_scratch"]
                is True
            )

    @staticmethod
    def test_get_gem_amount_required_to_craft_badge() -> None:
        assert sack_of_gems.get_gem_amount_required_to_craft_badge() == 2000

    @staticmethod
    def test_main() -> None:
        with mock.patch(
            "src.sack_of_gems.load_sack_of_gems_price",
            return_value=Decimal("0.40"),
        ):
            assert sack_of_gems.main() is True
