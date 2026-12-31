import re
import unittest
from decimal import Decimal

import pytest

from src import (
    transaction_fee,
)


class TestTransactionFeeMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert transaction_fee.main() is True

    @staticmethod
    def test_compute_sell_price_without_fee_small_prices() -> None:
        expected = {
            Decimal("0.03"): Decimal("0.01"),
            Decimal("0.10"): Decimal("0.08"),
            Decimal("0.21"): Decimal("0.19"),
            Decimal("0.30"): Decimal("0.27"),
            Decimal("0.44"): Decimal("0.39"),
            Decimal("0.66"): Decimal("0.59"),
        }

        for price_including_fee, price_without_fee in expected.items():
            assert (
                transaction_fee.compute_sell_price_without_fee(price_including_fee)
                == price_without_fee
            )
            assert transaction_fee.compute_sell_price_without_fee(
                price_including_fee
            ) == transaction_fee.get_ground_truth_sell_price_without_fee(
                price_including_fee,
            )

    @staticmethod
    def test_compute_sell_price_without_fee_larger_prices() -> None:
        assert transaction_fee.compute_sell_price_without_fee(
            Decimal("1.00")
        ) == Decimal(
            "0.87",
        )
        assert transaction_fee.compute_sell_price_without_fee(
            Decimal("2.50")
        ) == Decimal(
            "2.16",
        )

    @staticmethod
    def test_compute_sell_price_without_fee_accepts_int_and_float() -> None:
        # JSON sentinels may be ints and API responses floats: both are normalized.
        assert transaction_fee.compute_sell_price_without_fee(1) == Decimal("0.87")
        assert transaction_fee.compute_sell_price_without_fee(2.5) == Decimal("2.16")
        assert transaction_fee.to_cents(-1) == -100

    @staticmethod
    def test_ground_truth_fee_rejects_large_prices() -> None:
        with pytest.raises(ValueError, match=re.escape("0.66")):
            transaction_fee.get_ground_truth_sell_price_without_fee(Decimal("1.00"))
