import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

import requests
import responses

MOCK_LISTING_HTML = """<html><body>
<script>
var g_rgAssets = {"753":{"6":{"123":{"owner_actions":[{"link":"javascript:GetGooValue( '6', '123', 753, 3, 1 )","name":"Turn into Gems..."}]}}}};
var g_rgListingInfo = {"marketable":1};
Market_LoadOrderSpread( 123456789 );
</script>
</body></html>
"""

MOCK_ORDERBOOK_DATA = {
    "data": {
        "success": True,
        "data": {
            "amtMaxBuyOrder": 20,
            "amtMinSellOrder": 25,
            "eCurrency": 3,
            "cBuyOrders": 100,
            "cSellOrders": 10,
            "rgCompactBuyOrders": [20, 100],
            "rgCompactSellOrders": [25, 10],
        },
    },
}

MOCK_ORDERBOOK_ETAG = '"mock-etag-v1"'

MOCK_ACTIONS_SEARCH_DATA = {
    "data": {
        "total_count": 1,
        "results": [
            {
                "asset_description": {"market_hash_name": "290970-1849 Booster Pack"},
                "cBuyOrders": 100,
                "cSellOrders": 1,
                "eCurrency": 3,
                "strMinSellSubtotal": "0,98€",
            },
        ],
    },
}


def orderbook_callback(request: requests.PreparedRequest) -> tuple[int, dict, str]:
    # Mimic ETag conditional caching: 304 Not Modified when If-None-Match matches.
    if request.headers.get("If-None-Match") == MOCK_ORDERBOOK_ETAG:
        return (304, {"ETag": MOCK_ORDERBOOK_ETAG}, "")
    return (
        200,
        {"ETag": MOCK_ORDERBOOK_ETAG, "Content-Type": "application/json"},
        json.dumps(MOCK_ORDERBOOK_DATA),
    )


_LISTING_QUERY_DATA = {
    "queries": [
        {
            "queryKey": ["market", "listing", 753, "290970-1849 Booster Pack"],
            "state": {
                "data": {
                    "item_nameid": 999888777,
                    "marketable": 1,
                    "assets": {
                        "753": {
                            "6": {
                                "123": {
                                    "owner_actions": [
                                        {
                                            "link": "javascript:GetGooValue( '6', '123', 753, 5, 1 )",
                                            "name": "Turn into Gems...",
                                        },
                                    ],
                                },
                            },
                        },
                    },
                },
            },
        },
    ],
}

MOCK_LISTING_HTML_SSR = (
    "<html><body><script>window.SSR.renderContext = "
    + json.dumps({"queryData": json.dumps(_LISTING_QUERY_DATA)})
    + ";</script></body></html>"
)

_SEARCH_QUERY_DATA = {
    "queries": [
        {
            "queryKey": ["market", "search"],
            "state": {
                "data": {
                    "total_count": 1,
                    "results": [
                        {
                            "hash_name": "290970-1849 Booster Pack",
                            "sell_listings": 1,
                            "sell_price": 98,
                            "sell_price_text": "0,98€",
                        },
                    ],
                },
            },
        },
    ],
}

MOCK_SEARCH_PAGE_HTML = (
    "<html><body><script>window.SSR.renderContext = "
    + json.dumps({"queryData": json.dumps(_SEARCH_QUERY_DATA)})
    + ";</script></body></html>"
)

DUMMY_COOKIE = {
    "browserid": "dummy_browserid",
    "sessionid": "dummy_sessionid",
    "steamDidLoginRefresh": "dummy_steamDidLoginRefresh",
    "steamLoginSecure": "dummy_steamLoginSecure",
}

TEST_STATE: dict[str, str] = {}

requests_mock = responses.RequestsMock(assert_all_requests_are_fired=False)
patchers: list[Any] = []


def create_synthetic_data(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)

    def write_json(name: str, payload: object) -> None:
        (data_dir / name).write_text(json.dumps(payload), encoding="utf-8")

    listing_hash = "290970-1849 Booster Pack"
    badges = [
        {"appid": 220, "name": "Half-Life 2", "series": 1, "price": "750"},
        {"appid": 290970, "name": "1849", "series": 1, "price": "400"},
    ]
    badge_javascript = json.dumps(badges, separators=(",", ":"))
    for name in (
        "booster_game_creator.txt",
        "booster_game_creator_from_javascript.txt",
    ):
        (data_dir / name).write_text(
            f"# Reference: synthetic fixture\n{badge_javascript}\n",
            encoding="utf-8",
        )

    write_json(
        "listings.json",
        {
            listing_hash: {
                "sell_listings": 1,
                "sell_price": 100,
                "sell_price_text": "1,00€",
            },
        },
    )
    write_json(
        "listings_for_foil_cards.json",
        {
            "1-A (Foil)": {
                "sell_listings": 1,
                "sell_price": 10,
                "sell_price_text": "0,10€",
            }
        },
    )
    write_json(
        "listing_details.json",
        {
            listing_hash: {
                "item_nameid": 123456789,
                "is_marketable": True,
                "item_type_no": 3,
            },
        },
    )
    write_json(
        "steam_card_exchange.json",
        {"data": [[[290970, "1849"], 5]]},
    )
    for category in ("profile_backgrounds", "emoticons"):
        for rarity in (1, 2):
            write_json(
                f"listings_for_{category}_rarity_tag_droprate_{rarity}.json",
                {
                    f"1-{category}-{rarity}": {
                        "sell_listings": 1,
                        "sell_price": 100,
                        "sell_price_text": "1,00€",
                    },
                },
            )


def setup_environment() -> None:
    # Run the whole test suite offline with mocked endpoints and synthetic data.
    tmp_dir = tempfile.mkdtemp(prefix="steam-market-tests-")
    TEST_STATE["tmp_dir"] = tmp_dir

    data_dir = str(Path(tmp_dir) / "data") + "/"
    create_synthetic_data(Path(tmp_dir) / "data")

    cookie_file = Path(tmp_dir) / "personal_info.json"
    cookie_file.write_text(json.dumps(DUMMY_COOKIE), encoding="utf8")

    requests_mock.start()
    requests_mock.add(
        responses.GET,
        re.compile(r"https://steamcommunity\.com/market/listings/\d+/.*"),
        body=MOCK_LISTING_HTML,
        status=200,
        content_type="text/html",
    )
    requests_mock.add_callback(
        responses.GET,
        "https://steamcommunity.com/market/orderbook",
        callback=orderbook_callback,
    )
    # /market/search/render is dead (404) since the 2026 redesign; /market/actions?q=Search is the fallback.
    requests_mock.add(
        responses.GET,
        "https://steamcommunity.com/market/search/render/",
        status=404,
    )
    requests_mock.add(
        responses.GET,
        "https://steamcommunity.com/market/actions",
        json=MOCK_ACTIONS_SEARCH_DATA,
        status=200,
    )
    requests_mock.add(
        responses.GET,
        "https://steamcommunity.com/market/search/",
        body=MOCK_SEARCH_PAGE_HTML,
        status=200,
        content_type="text/html",
    )
    requests_mock.add(responses.GET, "https://steamcommunity.com/", status=200)

    patchers.extend(
        mock.patch(target, return_value=data_dir)
        for target in (
            "src.utils.get_data_folder",
            "src.inventory_utils.get_data_folder",
        )
    )
    patchers.append(
        mock.patch(
            "src.personal_info.get_steam_cookie_file_name",
            return_value=str(cookie_file),
        ),
    )
    patchers.append(mock.patch("time.sleep"))

    for patcher in patchers:
        patcher.start()


def teardown_environment() -> None:
    for patcher in patchers:
        patcher.stop()
    patchers.clear()

    requests_mock.stop()
    requests_mock.reset()

    shutil.rmtree(TEST_STATE["tmp_dir"], ignore_errors=True)


MOCK_STEAM_INVENTORY = {
    "rgDescriptions": {
        "desc1": {
            "market_hash_name": "290970-1849 Booster Pack",
            "appid": "290970",
            "classid": "class1",
            "instanceid": "inst1",
            "type": "Booster Pack",
            "marketable": 1,
        },
        "desc2": {
            "market_hash_name": "440-TF2 Booster Pack",
            "appid": "440",
            "classid": "class2",
            "instanceid": "inst2",
            "type": "Booster Pack",
            "marketable": 0,
        },
    },
    "rgInventory": {
        "item1": {
            "classid": "class1",
            "instanceid": "inst1",
            "id": "asset111",
            "amount": "1",
            "pos": 1,
        },
        "item2": {
            "classid": "class2",
            "instanceid": "inst2",
            "id": "asset222",
            "amount": "1",
            "pos": 2,
        },
    },
}
