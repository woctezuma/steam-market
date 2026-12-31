import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

import pytest
import responses
from requests.exceptions import ConnectionError, ReadTimeout

from src import (
    creation_time_utils,
    market_order,
)
from src.exceptions import (
    MissingDataError,
    RateLimitError,
)
from tests.helpers import (
    MOCK_ORDERBOOK_ETAG,
    requests_mock,
)


class TestMarketOrderMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert market_order.main() is True

    @staticmethod
    def test_download_market_order_data_via_orderbook() -> None:
        bid_price, ask_price, bid_volume, ask_volume, etag = (
            market_order.download_market_order_data("290970-1849 Booster Pack")
        )

        # Amounts are integer cents in the mock: bid 20 -> 0.20 EUR, ask 25 -> 0.25 EUR
        assert (bid_price, ask_price, bid_volume, ask_volume) == (
            Decimal("0.2"),
            Decimal("0.25"),
            100,
            10,
        )
        assert etag == MOCK_ORDERBOOK_ETAG

    @staticmethod
    def test_download_market_order_data_etag_caching() -> None:
        listing_hash = "290970-1849 Booster Pack"

        bid_price, ask_price, bid_volume, ask_volume, etag = (
            market_order.download_market_order_data(listing_hash)
        )
        assert etag == MOCK_ORDERBOOK_ETAG

        previous_market_order_data = {
            "bid": bid_price,
            "ask": ask_price,
            "bid_volume": bid_volume,
            "ask_volume": ask_volume,
            "etag": etag,
        }

        # Second call sends If-None-Match and gets 304: cached values are returned.
        result = market_order.download_market_order_data(
            listing_hash,
            previous_market_order_data=previous_market_order_data,
        )

        assert result == (bid_price, ask_price, bid_volume, ask_volume, etag)
        assert (
            requests_mock.calls[-1].request.headers["If-None-Match"]
            == MOCK_ORDERBOOK_ETAG
        )


class TestMarketOrderDeepMethods(unittest.TestCase):
    @staticmethod
    def test_parse_market_order_data_variants() -> None:
        assert market_order.parse_market_order_data({"data": "not a dict"}) == (
            Decimal(-1),
            Decimal(-1),
            -1,
            -1,
        )

        bid, ask, bid_volume, ask_volume = market_order.parse_market_order_data(
            {"data": {"data": {"amtMaxBuyOrder": 20}}},
        )

        assert (bid, ask, bid_volume, ask_volume) == (
            Decimal("0.2"),
            Decimal(-1),
            -1,
            -1,
        )

        bid, ask, bid_volume, ask_volume = market_order.parse_market_order_data(
            {
                "amtMaxBuyOrder": 20.5,
                "amtMinSellOrder": 25,
                "rgCompactBuyOrders": [20, 100],
                "rgCompactSellOrders": [25, 10],
            },
        )

        assert (bid, ask, bid_volume, ask_volume) == (
            Decimal("0.205"),
            Decimal("0.25"),
            100,
            10,
        )

    @staticmethod
    def test_download_market_order_data_timeouts() -> None:
        for exception in (ReadTimeout(), ConnectionError()):
            with responses.RequestsMock(
                assert_all_requests_are_fired=True,
            ) as local_mock:
                local_mock.add(
                    responses.GET,
                    market_order.get_steam_market_order_url(),
                    body=exception,
                )

                result = market_order.download_market_order_data("1-A Booster Pack")

            assert result == (Decimal(-1), Decimal(-1), -1, -1, None)

    @staticmethod
    def test_download_market_order_data_invalid_json() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
            local_mock.add(
                responses.GET,
                market_order.get_steam_market_order_url(),
                body="not json",
                status=200,
            )

            result = market_order.download_market_order_data(
                "1-A Booster Pack",
                previous_market_order_data={"etag": "previous-etag"},
                verbose=True,
            )

        assert result == (Decimal(-1), Decimal(-1), -1, -1, "previous-etag")

    @staticmethod
    def test_download_market_order_data_rate_limit() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
            local_mock.add(
                responses.GET,
                market_order.get_steam_market_order_url(),
                status=429,
            )

            with pytest.raises(RateLimitError, match="Rate-limited by Steam"):
                market_order.download_market_order_data("1-A Booster Pack")

    @staticmethod
    def test_download_market_order_data_verbose() -> None:
        bid, ask, bid_volume, ask_volume, _etag = (
            market_order.download_market_order_data(
                "290970-1849 Booster Pack",
                verbose=True,
            )
        )

        assert (bid, ask, bid_volume, ask_volume) == (
            Decimal("0.2"),
            Decimal("0.25"),
            100,
            10,
        )

    @staticmethod
    def test_is_dummy_market_order_data() -> None:
        assert market_order.is_dummy_market_order_data(
            {
                "bid": Decimal(-1),
                "ask": Decimal(-1),
                "bid_volume": -1,
                "ask_volume": -1,
            },
        )
        assert not market_order.is_dummy_market_order_data(
            {
                "bid": Decimal("0.2"),
                "ask": Decimal(-1),
                "bid_volume": -1,
                "ask_volume": -1,
            },
        )

    @staticmethod
    def test_has_a_recent_timestamp() -> None:
        assert market_order.has_a_recent_timestamp({"update_timestamp": 100}, 50)
        assert not market_order.has_a_recent_timestamp({"update_timestamp": 100}, 150)

    @staticmethod
    def test_download_market_order_data_batch() -> None:
        badge_data = {"1": {"listing_hash": "1-A Booster Pack"}}
        download_result = (Decimal("0.2"), Decimal("0.3"), 1, 2, "etag")

        with (
            mock.patch(
                "src.market_order.get_item_nameid_batch",
                return_value={"1-A Booster Pack": {"is_marketable": True}},
            ),
            mock.patch(
                "src.market_order.force_update_sessionid",
                side_effect=lambda cookie: cookie,
            ),
            mock.patch(
                "src.market_order.download_market_order_data",
                return_value=download_result,
            ) as download_mock,
        ):
            market_order_dict = market_order.download_market_order_data_batch(
                badge_data,
                save_to_disk=False,
            )

            assert market_order_dict["1-A Booster Pack"]["bid"] == Decimal("0.2")
            assert market_order_dict["1-A Booster Pack"]["is_marketable"] is True
            assert "update_timestamp" in market_order_dict["1-A Booster Pack"]

            recent_dict = {
                "1-A Booster Pack": {
                    "bid": Decimal("0.2"),
                    "ask": Decimal("0.3"),
                    "bid_volume": 1,
                    "ask_volume": 2,
                    "update_timestamp": creation_time_utils.to_timestamp(
                        creation_time_utils.get_current_time(),
                    ),
                },
            }

            download_mock.reset_mock()

            result = market_order.download_market_order_data_batch(
                badge_data,
                market_order_dict=recent_dict,
                save_to_disk=False,
                verbose=True,
            )

            download_mock.assert_not_called()
            assert result == recent_dict

            dummy_dict = {
                "1-A Booster Pack": {
                    "bid": Decimal(-1),
                    "ask": Decimal(-1),
                    "bid_volume": -1,
                    "ask_volume": -1,
                    "update_timestamp": creation_time_utils.to_timestamp(
                        creation_time_utils.get_current_time(),
                    ),
                },
            }

            market_order.download_market_order_data_batch(
                badge_data,
                market_order_dict=dummy_dict,
                save_to_disk=False,
                allow_to_skip_dummy_data=True,
            )

            download_mock.assert_not_called()

            market_order.download_market_order_data_batch(
                badge_data,
                market_order_dict=dummy_dict,
                save_to_disk=False,
                allow_to_skip_dummy_data=False,
            )

            download_mock.assert_called_once()

    @staticmethod
    def test_download_market_order_data_batch_rate_limit() -> None:
        badge_data = {"1": {"listing_hash": "1-A Booster Pack"}}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "market_orders.json")

            with (
                mock.patch(
                    "src.market_order.get_item_nameid_batch",
                    return_value={"1-A Booster Pack": {"is_marketable": True}},
                ),
                mock.patch(
                    "src.market_order.force_update_sessionid",
                    side_effect=lambda cookie: cookie,
                ),
                mock.patch(
                    "src.market_order.download_market_order_data",
                    return_value=(Decimal("0.2"), Decimal("0.3"), 1, 2, "etag"),
                ),
                mock.patch(
                    "src.market_order.get_rate_limits",
                    return_value={"max_num_queries": 0, "cooldown": 0},
                ),
            ):
                market_order_dict = market_order.download_market_order_data_batch(
                    badge_data,
                    save_to_disk=True,
                    market_order_output_file_name=file_name,
                )

            assert Path(file_name).exists()
            assert "1-A Booster Pack" in market_order_dict

    @staticmethod
    def test_download_market_order_data_batch_cooldown_order() -> None:
        badge_data = {str(i): {"listing_hash": f"{i}-A"} for i in range(1, 4)}
        events: list[object] = []

        def record_request(*_args: object, **_kwargs: object) -> tuple:
            events.append("request")
            return Decimal("0.2"), Decimal("0.3"), 1, 2, "etag"

        with (
            mock.patch("src.market_order.get_cookie_dict", return_value={}),
            mock.patch(
                "src.market_order.force_update_sessionid",
                side_effect=lambda cookie: cookie,
            ),
            mock.patch(
                "src.market_order.get_item_nameid_batch",
                return_value={f"{i}-A": {"is_marketable": True} for i in range(1, 4)},
            ),
            mock.patch(
                "src.market_order.download_market_order_data",
                side_effect=record_request,
            ),
            mock.patch(
                "src.market_order.get_rate_limits",
                return_value={"max_num_queries": 2, "cooldown": 0},
            ),
            mock.patch(
                "src.rate_limit_utils.time.sleep",
                side_effect=lambda seconds: events.append(("sleep", seconds)),
            ),
        ):
            market_order.download_market_order_data_batch(
                badge_data,
                save_to_disk=False,
            )

        assert events == [
            "request",
            "request",
            ("sleep", 0),
            "request",
        ]

    @staticmethod
    def test_load_market_order_data() -> None:
        badge_data = {"1": {"listing_hash": "1-A Booster Pack"}}

        with (
            mock.patch(
                "src.market_order.load_market_order_data_from_disk",
                return_value={"1-A Booster Pack": {"bid": Decimal("0.2")}},
            ),
        ):
            assert market_order.load_market_order_data(
                badge_data,
                retrieve_market_orders_online=False,
            ) == {"1-A Booster Pack": {"bid": Decimal("0.2")}}

            assert market_order.load_market_order_data(
                badge_data,
                retrieve_market_orders_online=False,
                trim_output=True,
            ) == {"1-A Booster Pack": {"bid": Decimal("0.2")}}

        with (
            mock.patch(
                "src.market_order.load_market_order_data_from_disk",
                return_value={},
            ),
        ):
            assert (
                market_order.load_market_order_data(
                    badge_data,
                    retrieve_market_orders_online=False,
                    trim_output=True,
                )
                == {}
            )

        with (
            mock.patch(
                "src.market_order.load_market_order_data_from_disk",
                return_value={},
            ),
            mock.patch(
                "src.market_order.download_market_order_data_batch",
                return_value={},
            ),
            pytest.raises(MissingDataError, match="Market order data is missing"),
        ):
            market_order.load_market_order_data(
                badge_data,
                retrieve_market_orders_online=True,
                trim_output=True,
            )
