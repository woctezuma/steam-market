# Objective: retrieve the ask and bid for Booster Packs.

import json
import time
from contextlib import suppress
from datetime import timedelta
from http import HTTPStatus
from typing import Any, Final

import requests
from requests.exceptions import ConnectionError, ReadTimeout

from src.api_utils import INTER_REQUEST_COOLDOWN_FIELD, get_rate_limits
from src.cookie_utils import force_update_sessionid
from src.creation_time_utils import get_current_time, to_timestamp
from src.exceptions import MissingDataError, RateLimitError
from src.json_utils import load_json, save_json
from src.market_listing import get_item_nameid_batch
from src.personal_info import (
    get_cookie_dict,
    update_and_save_cookie_to_disk_if_values_changed,
)
from src.utils import TIMEOUT_IN_SECONDS, get_jar, get_market_order_file_name

type MarketOrderData = dict[str, Any]

UPDATE_COOLDOWN_FIELD: Final[str] = "update_timestamp"
UPDATE_COOLDOWN_IN_HOURS: Final[int] = 72


def get_steam_market_order_url() -> str:
    # Since the 2026 market redesign, /market/itemordershistogram is dead ({"success":104});
    # the name-based /market/orderbook queryAction route is the replacement.
    return "https://steamcommunity.com/market/orderbook"


def get_market_order_parameters(listing_hash: str) -> dict[str, str]:
    return {
        "q": "Load",
        # [appid, market_hash_name]: appid 753 is the Community app hosting these items
        "qp": json.dumps([753, listing_hash]),
        "cc": "FR",
        "l": "english",
        "currency": "3",
        "two_factor": "0",
    }


def get_market_order_headers() -> dict[str, str]:
    return {
        "Accept": "*/*",
        "Accept-Encoding": "gzip, deflate, br",
        "Accept-Language": "fr,fr-FR;q=0.8,en-US;q=0.5,en;q=0.3",
        "Connection": "keep-alive",
        "Host": "steamcommunity.com",
        "If-Modified-Since": "Tue, 01 Nov 2022 00:00:00 GMT",
        "Referer": "https://steamcommunity.com/market/",
        "x-valve-request-type": "queryAction",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:106.0) Gecko/20100101 Firefox/106.0",
        "X-Requested-With": "XMLHttpRequest",
    }


def parse_market_order_data(result: dict[str, Any]) -> tuple[float, float, int, int]:
    # The orderbook route wraps the payload: {"data": {"success": true, "data": {...}}}.
    # Amounts are integer minor units (cents for currency 3 = EUR).
    payload = result.get("data", result)
    if isinstance(payload, dict):
        payload = payload.get("data", payload)
    if not isinstance(payload, dict):
        payload = {}

    buy_order_ladder = payload.get("rgCompactBuyOrders") or []
    sell_order_ladder = payload.get("rgCompactSellOrders") or []

    bid_in_cents = payload.get("amtMaxBuyOrder")
    ask_in_cents = payload.get("amtMinSellOrder")

    bid_price = bid_in_cents / 100 if isinstance(bid_in_cents, (int, float)) else -1
    ask_price = ask_in_cents / 100 if isinstance(ask_in_cents, (int, float)) else -1

    # Compact ladders alternate [price, volume, price, volume, ...]
    bid_volume = buy_order_ladder[1] if len(buy_order_ladder) > 1 else -1
    ask_volume = sell_order_ladder[1] if len(sell_order_ladder) > 1 else -1

    return bid_price, ask_price, bid_volume, ask_volume


def download_market_order_data(
    listing_hash: str,
    *,
    previous_market_order_data: MarketOrderData | None = None,
    verbose: bool = False,
) -> tuple[float, float, int, int, str | None]:
    cookie = get_cookie_dict()
    has_secured_cookie = bool(len(cookie) > 0)

    url = get_steam_market_order_url()
    req_data = get_market_order_parameters(listing_hash)

    headers = get_market_order_headers()
    previous_etag = None
    if previous_market_order_data is not None:
        previous_etag = previous_market_order_data.get("etag")
        if previous_etag is not None:
            # Conditional request: Steam answers 304 Not Modified if the book is unchanged.
            headers["If-None-Match"] = str(previous_etag)

    try:
        if has_secured_cookie:
            resp_data = requests.get(
                url,
                params=req_data,
                cookies=cookie,
                headers=headers,
                timeout=TIMEOUT_IN_SECONDS,
            )
        else:
            resp_data = requests.get(
                url,
                params=req_data,
                headers=headers,
                timeout=TIMEOUT_IN_SECONDS,
            )
    except ReadTimeout:
        print(f"[WARNING] Request timeout for {listing_hash}.")
        resp_data = None
    except ConnectionError:
        resp_data = None

    if (
        resp_data is not None
        and resp_data.status_code == HTTPStatus.NOT_MODIFIED
        and previous_market_order_data is not None
    ):
        # 304: reuse the cached values instead of downloading the order book again.
        if verbose:
            print(f"Order book unchanged (304) for {listing_hash}.")
        return (
            float(previous_market_order_data["bid"]),
            float(previous_market_order_data["ask"]),
            int(previous_market_order_data["bid_volume"]),
            int(previous_market_order_data["ask_volume"]),
            previous_etag,
        )

    if (
        resp_data is not None
        and resp_data.ok
        and resp_data.status_code != HTTPStatus.NOT_MODIFIED
    ):
        result = resp_data.json()

        if has_secured_cookie:
            jar = get_jar(resp_data)
            cookie = update_and_save_cookie_to_disk_if_values_changed(cookie, jar)

        bid_price, ask_price, bid_volume, ask_volume = parse_market_order_data(result)
        etag = resp_data.headers.get("ETag")
    else:
        if resp_data is not None:
            status_code = resp_data.status_code
            error_reason = resp_data.reason
            if verbose:
                print(f"Wrong status code ({status_code}): {error_reason}.")
            if status_code == HTTPStatus.TOO_MANY_REQUESTS:
                error_message = (
                    f"Rate-limited by Steam (status {status_code}) for {listing_hash}. "
                )
                error_message += (
                    "Wait for a while and double-check rate-limits before trying again."
                )
                raise RateLimitError(error_message)

        bid_price = -1
        bid_volume = -1
        ask_price = -1
        ask_volume = -1
        # Keep the previous ETag so that a later retry can still use it.
        etag = previous_etag

    if verbose:
        print(
            f"Listing: {listing_hash} ; ask: {ask_price:.2f}€ ({ask_volume}) ; bid: {bid_price:.2f}€ ({bid_volume})",
        )

    return bid_price, ask_price, bid_volume, ask_volume, etag


def is_dummy_market_order_data(
    market_order_data: MarketOrderData,
) -> bool:
    bid_price = market_order_data["bid"]
    ask_price = market_order_data["ask"]
    bid_volume = market_order_data["bid_volume"]
    ask_volume = market_order_data["ask_volume"]

    return bid_price < 0 and ask_price < 0 and bid_volume < 0 and ask_volume < 0


def has_a_recent_timestamp(
    market_order_data: MarketOrderData,
    threshold_timestamp: int,
) -> bool:
    last_update_timestamp = market_order_data[UPDATE_COOLDOWN_FIELD]

    return threshold_timestamp < last_update_timestamp


def download_market_order_data_batch(
    badge_data: dict[str, dict],
    market_order_dict: dict[str, dict] | None = None,
    *,
    verbose: bool = False,
    save_to_disk: bool = True,
    market_order_output_file_name: str | None = None,
    listing_details_output_file_name: str | None = None,
    enforce_cooldown: bool = True,
    allow_to_skip_dummy_data: bool = False,
) -> dict[str, dict]:
    if market_order_output_file_name is None:
        market_order_output_file_name = get_market_order_file_name()

    # Pre-retrieval of item name ids

    listing_hashes = [badge_data[app_id]["listing_hash"] for app_id in badge_data]

    item_nameids = get_item_nameid_batch(
        listing_hashes,
        listing_details_output_file_name=listing_details_output_file_name,
    )

    # Retrieval of market orders (bid, ask)

    cookie = get_cookie_dict()
    cookie = force_update_sessionid(cookie)
    has_secured_cookie = bool(len(cookie) > 0)

    rate_limits = get_rate_limits("market_order", has_secured_cookie=has_secured_cookie)

    if market_order_dict is None:
        market_order_dict = {}

    query_count = 0

    current_time = get_current_time()
    update_timestamp = to_timestamp(current_time)
    threshold_timestamp = to_timestamp(
        current_time - timedelta(hours=UPDATE_COOLDOWN_IN_HOURS),
    )

    for app_id in badge_data:
        listing_hash = badge_data[app_id]["listing_hash"]

        with suppress(KeyError):
            last_update_timestamp = market_order_dict[listing_hash][
                UPDATE_COOLDOWN_FIELD
            ]
            if (
                enforce_cooldown
                and has_a_recent_timestamp(
                    market_order_dict[listing_hash],
                    threshold_timestamp,
                )
                and (
                    allow_to_skip_dummy_data
                    or not is_dummy_market_order_data(market_order_dict[listing_hash])
                )
            ):
                if verbose:
                    print(
                        f"Skipping download of orders for {listing_hash} (last updated: {last_update_timestamp}).",
                    )
                continue

        bid_price, ask_price, bid_volume, ask_volume, etag = download_market_order_data(
            listing_hash,
            previous_market_order_data=market_order_dict.get(listing_hash),
            verbose=verbose,
        )

        market_order_dict[listing_hash] = {}
        market_order_dict[listing_hash]["bid"] = bid_price
        market_order_dict[listing_hash]["ask"] = ask_price
        market_order_dict[listing_hash]["bid_volume"] = bid_volume
        market_order_dict[listing_hash]["ask_volume"] = ask_volume
        market_order_dict[listing_hash]["etag"] = etag
        market_order_dict[listing_hash]["is_marketable"] = item_nameids[listing_hash][
            "is_marketable"
        ]
        market_order_dict[listing_hash][UPDATE_COOLDOWN_FIELD] = update_timestamp

        if query_count >= rate_limits["max_num_queries"]:
            if save_to_disk:
                save_json(market_order_dict, market_order_output_file_name)

            cooldown_duration = rate_limits["cooldown"]
            print(
                f"Number of queries {query_count} reached. Cooldown: {cooldown_duration} seconds",
            )
            time.sleep(cooldown_duration)
            query_count = 0

        time.sleep(rate_limits[INTER_REQUEST_COOLDOWN_FIELD])
        query_count += 1

    if save_to_disk:
        save_json(market_order_dict, market_order_output_file_name)

    return market_order_dict


def load_market_order_data(
    badge_data: dict[str, dict],
    *,
    trim_output: bool = False,
    retrieve_market_orders_online: bool = True,
    verbose: bool = False,
) -> dict[str, dict]:
    market_order_dict = load_market_order_data_from_disk()

    if retrieve_market_orders_online:
        market_order_dict = download_market_order_data_batch(
            badge_data,
            save_to_disk=True,
            market_order_dict=market_order_dict,
            verbose=verbose,
        )

    if trim_output:
        trimmed_market_order_dict, app_ids_with_missing_data = trim_market_order_data(
            badge_data,
            market_order_dict,
        )

        if retrieve_market_orders_online and app_ids_with_missing_data:
            error_message = (
                "Market order data is missing for "
                f"{len(app_ids_with_missing_data)} appIDs despite online retrieval."
            )
            raise MissingDataError(error_message)

    else:
        trimmed_market_order_dict = market_order_dict

    return trimmed_market_order_dict


def trim_market_order_data(
    badge_data: dict[str, dict],
    market_order_dict: dict[str, dict],
) -> tuple[dict[str, dict], list[str]]:
    trimmed_market_order_dict: dict[str, dict] = {}
    app_ids_with_missing_data = []

    for app_id in badge_data:
        listing_hash = badge_data[app_id]["listing_hash"]

        try:
            market_data = market_order_dict[listing_hash]
        except KeyError:
            print(
                f"[{listing_hash}] Market order data is not available offline. Allow downloading it!",
            )
            app_ids_with_missing_data.append(app_id)
            continue

        trimmed_market_order_dict[listing_hash] = {}
        trimmed_market_order_dict[listing_hash] = market_data

    print()

    return trimmed_market_order_dict, app_ids_with_missing_data


def load_market_order_data_from_disk(
    market_order_output_file_name: str | None = None,
) -> dict[str, dict]:
    if market_order_output_file_name is None:
        market_order_output_file_name = get_market_order_file_name()

    try:
        market_order_dict = load_json(market_order_output_file_name)
    except FileNotFoundError:
        market_order_dict = {}

    return market_order_dict


def main() -> bool:
    listing_hash = "290970-1849 Booster Pack"

    # Download based on a listing hash (name-based, since the 2026 redesign)

    _bid_price, _ask_price, _bid_volume, _ask_volume, _etag = (
        download_market_order_data(
            listing_hash,
            verbose=True,
        )
    )

    # Download based on badge data

    app_id = listing_hash.split("-", maxsplit=1)[0]

    badge_data: dict[str, dict] = {app_id: {}}
    badge_data[app_id]["listing_hash"] = listing_hash

    download_market_order_data_batch(
        badge_data,
        save_to_disk=False,
        verbose=True,
    )

    # Test listing hashes with special characters (handled by the JSON-encoded qp parameter)

    listing_hashes = [
        "614910-#monstercakes Booster Pack",
        "505730-Holy Potatoes! We’re in Space?! Booster Pack",
    ]
    for listing_hash_to_test in listing_hashes:
        _bid_price, _ask_price, _bid_volume, _ask_volume, _etag = (
            download_market_order_data(
                listing_hash_to_test,
                verbose=True,
            )
        )

    return True


if __name__ == "__main__":
    main()
