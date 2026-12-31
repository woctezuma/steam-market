import unittest
from unittest import mock

import market_arbitrage


class TestMarketArbitrageMethods(unittest.TestCase):
    @staticmethod
    def test_apply_workflow() -> None:
        flag = market_arbitrage.apply_workflow(
            retrieve_listings_from_scratch=False,
            retrieve_market_orders_online=False,
        )

        assert flag

    @staticmethod
    def test_apply_workflow_preserves_offline_mode() -> None:
        with (
            mock.patch(
                "market_arbitrage.get_filtered_badge_data",
                return_value={},
            ),
            mock.patch(
                "market_arbitrage.load_market_order_data",
                return_value={},
            ) as load_mock,
            mock.patch("market_arbitrage.find_badge_arbitrages", return_value={}),
            mock.patch("market_arbitrage.print_gem_price_reminder"),
            mock.patch("market_arbitrage.print_arbitrages"),
            mock.patch(
                "market_arbitrage.update_badge_arbitrages_with_latest_market_order_data",
                return_value={},
            ) as update_mock,
        ):
            market_arbitrage.apply_workflow(
                retrieve_listings_from_scratch=False,
                retrieve_market_orders_online=False,
            )

        assert load_mock.call_args.kwargs["retrieve_market_orders_online"] is False
        assert update_mock.call_args.kwargs["retrieve_market_orders_online"] is False

    @staticmethod
    def test_apply_workflow_with_marketability_update_and_transactions() -> None:
        listing_hash = "1-A Booster Pack"
        badge_data = {"1": {"listing_hash": listing_hash}}
        latest_arbitrages = {listing_hash: {"is_marketable": True}}
        prices = {listing_hash: 23}

        with (
            mock.patch(
                "market_arbitrage.get_filtered_badge_data",
                return_value=badge_data,
            ),
            mock.patch("market_arbitrage.load_market_order_data", return_value={}),
            mock.patch("market_arbitrage.find_badge_arbitrages", return_value={}),
            mock.patch("market_arbitrage.print_gem_price_reminder"),
            mock.patch("market_arbitrage.print_arbitrages"),
            mock.patch(
                "market_arbitrage.update_badge_arbitrages_with_latest_market_order_data",
                return_value=latest_arbitrages,
            ),
            mock.patch(
                "market_arbitrage.update_marketability_status",
                return_value={listing_hash: {"is_marketable": True}},
            ),
            mock.patch(
                "market_arbitrage.convert_arbitrages_for_batch_create_then_sell",
                return_value=prices,
            ),
            mock.patch(
                "market_arbitrage.create_then_sell_booster_packs_for_batch",
                return_value=({}, {}),
            ) as create_mock,
        ):
            result = market_arbitrage.apply_workflow(
                retrieve_listings_from_scratch=False,
                retrieve_market_orders_online=False,
                automatically_create_then_sell_booster_packs=True,
                enforce_update_of_marketability_status=True,
                profile_id="profile",
            )

        assert result is True
        create_mock.assert_called_once_with(
            prices,
            focus_on_marketable_items=True,
            profile_id="profile",
        )
