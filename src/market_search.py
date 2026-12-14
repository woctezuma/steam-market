# Objective: retrieve all the listings of 'Booster Packs' on the Steam Market,
#            along with the sell price, and the volume available at this price.

import json
import re
import time
from pathlib import Path
from typing import Any, Final

import requests
from requests.exceptions import ConnectionError

from src.api_utils import get_rate_limits
from src.json_utils import load_json, save_json
from src.personal_info import (
    get_cookie_dict,
    update_and_save_cookie_to_disk_if_values_changed,
)
from src.tag_utils import get_tag_drop_rate_str
from src.utils import (
    SEARCH_TIMEOUT_IN_SECONDS,
    find_first_value_for_key,
    get_jar,
    get_listing_output_file_name,
    iter_json_values,
    parse_ssr_query_data,
)


def get_steam_market_search_url() -> str:
    # Legacy JSON route; dead (404) since the 2026 market redesign.
    return "https://steamcommunity.com/market/search/render/"


def get_steam_market_search_page_url() -> str:
    return "https://steamcommunity.com/market/search/"


def parse_search_results_from_html(
    html_doc: str,
) -> tuple[int | None, list[dict[str, Any]]]:
    # The redesigned search page embeds its results in the SSR query cache.
    query_data = parse_ssr_query_data(html_doc)

    if query_data is None:
        return None, []

    results = [
        value
        for value in iter_json_values(query_data)
        if isinstance(value, dict) and "hash_name" in value
    ]

    total_count = None
    for key in ("total_count", "total", "cTotal"):
        total_raw = find_first_value_for_key(query_data, key)
        if total_raw is not None:
            try:
                total_count = int(total_raw)
            except (TypeError, ValueError):
                total_count = None
            break

    return total_count, results


MARKET_ACTIONS_SEARCH_PAGE_SIZE: Final[int] = 30


def get_steam_market_actions_url() -> str:
    return "https://steamcommunity.com/market/actions"


def get_market_action_headers() -> dict[str, str]:
    return {
        "Referer": get_steam_market_search_page_url(),
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:106.0) Gecko/20100101 Firefox/106.0",
        "x-valve-request-type": "queryAction",
    }


def get_market_action_search_parameters(
    start_index: int = 0,
    tag_item_class_no: int | None = None,
    tag_drop_rate_str: str | None = None,
    rarity: str | None = None,
) -> dict[str, str]:
    # Query for the post-2026 /market/actions?q=Search queryAction route:
    # the filters that used to be category_753_* URL params move inside the JSON-encoded qp.
    if tag_drop_rate_str is None:
        tag_drop_rate_str = get_tag_drop_rate_str(rarity=rarity)

    if tag_item_class_no is None:
        tag_item_class_no = get_tag_item_class_no_for_booster_packs()

    filters = {
        "753_Game": ["any"],
        "753_droprate": [tag_drop_rate_str],
        "753_item_class": [f"tag_item_class_{tag_item_class_no}"],
    }
    if tag_item_class_no == get_tag_item_class_no_for_trading_cards():
        filters["753_cardborder"] = ["tag_cardborder_1"]

    qp_payload = {
        "accessoryFilters": {},
        "appid": 753,
        "direction": 1,  # ascending
        "filters": filters,
        "price": {"eCurrency": 3},
        "sort": "name",
        "start": start_index,
        "strQuery": "",
    }

    return {"q": "Search", "qp": json.dumps([qp_payload])}


def parse_price_text_to_cents(price_text: str | None) -> int:
    if not price_text:
        return -1

    match = re.search(r"([\d,]+(?:\.\d+)?)", price_text.replace(" ", ""))
    if match is None:
        return -1

    raw_price = match.group(1)
    if "." not in raw_price and "," not in raw_price:
        # Whole units, e.g. "5€" -> 500 cents
        return int(raw_price) * 100

    # Separators are stripped, e.g. "0,98€" -> 98, "1,000.00$" -> 100000
    return int(raw_price.replace(",", "").replace(".", ""))


def parse_market_action_search_results(result: dict[str, Any]) -> dict[str, Any]:
    # Normalize the /market/actions?q=Search response to the legacy search/render shape:
    # {"total_count": ..., "results": [{"hash_name", "sell_listings", "sell_price", "sell_price_text"}]}
    payload = result.get("data", result)
    if not isinstance(payload, dict):
        payload = {}

    listings = []
    for item in payload.get("results") or []:
        asset_description = item.get("asset_description") or {}
        listing_hash = asset_description.get("market_hash_name")
        if not listing_hash:
            continue

        price_text = item.get("strMinSellSubtotal")
        listings.append(
            {
                "hash_name": listing_hash,
                "sell_listings": item.get("cSellOrders"),
                "sell_price": parse_price_text_to_cents(price_text),
                "sell_price_text": price_text,
            },
        )

    return {"total_count": payload.get("total_count"), "results": listings}


def get_tag_item_class_no_for_trading_cards() -> int:
    return 2


def get_tag_item_class_no_for_profile_backgrounds() -> int:
    return 3


def get_tag_item_class_no_for_emoticons() -> int:
    return 4


def get_tag_item_class_no_for_booster_packs() -> int:
    return 5


def get_search_parameters(
    start_index: int = 0,
    delta_index: int = 100,
    tag_item_class_no: int | None = None,
    tag_drop_rate_str: str | None = None,
    rarity: str | None = None,
    *,
    is_foil_trading_card: bool = True,
) -> dict[str, str]:
    if tag_drop_rate_str is None:
        tag_drop_rate_str = get_tag_drop_rate_str(rarity=rarity)

    if tag_item_class_no is None:
        # Typically, one of the following numbers:
        # 2: Trading Card
        # 3: Profile Background
        # 4: Emoticon
        # 5: Booster Pack
        tag_item_class_no = get_tag_item_class_no_for_booster_packs()

    # Sort by name to ensure that the download of listings is not affected by people buying/selling during the process.
    # Otherwise, it would be possible to sort columns by 'price' instead of by 'name',
    #                                 and in 'desc'-ending order rather than in 'asc'-ending order.
    column_to_sort_by = "name"
    sort_direction = "asc"

    params = {
        "norender": "1",
        "category_753_Game[]": "any",
        "category_753_droprate[]": tag_drop_rate_str,
        "category_753_item_class[]": f"tag_item_class_{tag_item_class_no}",
        "appid": "753",
        "sort_column": column_to_sort_by,
        "sort_dir": sort_direction,
        "start": str(start_index),
        "count": str(delta_index),
    }

    if tag_item_class_no == get_tag_item_class_no_for_trading_cards():
        params["category_753_cardborder[]"] = (
            "tag_cardborder_1" if is_foil_trading_card else "tag_cardborder_0"
        )

    return params


def get_all_listings(
    all_listings: dict[str, dict] | None = None,
    url: str | None = None,
    tag_item_class_no: int | None = None,
    tag_drop_rate_str: str | None = None,
    rarity: str | None = None,
    start_index: int = 0,
    listing_output_file_name: str | None = None,
) -> dict[str, dict]:
    if url is None:
        url = get_steam_market_search_url()

    cookie = get_cookie_dict()
    has_secured_cookie = bool(len(cookie) > 0)

    rate_limits = get_rate_limits(
        "market_search",
        has_secured_cookie=has_secured_cookie,
    )

    if all_listings is None:
        all_listings = {}

    num_listings = None

    query_count = 0
    delta_index = 100

    # /market/search/render is dead (404) since the 2026 market redesign:
    # fall back to /market/actions?q=Search (queryAction), then to the SSR search page.
    use_market_actions = False

    while (num_listings is None) or (start_index < num_listings):
        if num_listings is not None:
            print(f"[{start_index}/{num_listings}]")

        if query_count >= rate_limits["max_num_queries"]:
            if listing_output_file_name:
                print(f"Saving temporary data to {listing_output_file_name}.")
                save_json(all_listings, listing_output_file_name)

            cooldown_duration = rate_limits["cooldown"]
            print(
                f"Number of queries {query_count} reached. Cooldown: {cooldown_duration} seconds",
            )
            time.sleep(cooldown_duration)
            query_count = 0

        result: dict[str, Any] | None = None
        resp_data = None
        page_delta = delta_index

        if not use_market_actions:
            req_data = get_search_parameters(
                start_index=start_index,
                delta_index=delta_index,
                tag_item_class_no=tag_item_class_no,
                tag_drop_rate_str=tag_drop_rate_str,
                rarity=rarity,
            )

            try:
                if has_secured_cookie:
                    resp_data = requests.get(
                        url,
                        params=req_data,
                        cookies=cookie,
                        timeout=SEARCH_TIMEOUT_IN_SECONDS,
                    )
                else:
                    resp_data = requests.get(
                        url,
                        params=req_data,
                        timeout=SEARCH_TIMEOUT_IN_SECONDS,
                    )
            except ConnectionError:
                resp_data = None

            if resp_data is not None and resp_data.ok:
                try:
                    parsed_result = resp_data.json()
                except ValueError:
                    parsed_result = None

                if isinstance(parsed_result, dict):
                    result = parsed_result

                if has_secured_cookie:
                    jar = get_jar(resp_data)
                    cookie = update_and_save_cookie_to_disk_if_values_changed(
                        cookie,
                        jar,
                    )

            if result is None:
                # Legacy render route is dead: switch to the queryAction route.
                use_market_actions = True

        if use_market_actions:
            page_delta = MARKET_ACTIONS_SEARCH_PAGE_SIZE

            action_req_data = get_market_action_search_parameters(
                start_index=start_index,
                tag_item_class_no=tag_item_class_no,
                tag_drop_rate_str=tag_drop_rate_str,
                rarity=rarity,
            )
            actions_url = get_steam_market_actions_url()

            try:
                if has_secured_cookie:
                    resp_data = requests.get(
                        actions_url,
                        params=action_req_data,
                        cookies=cookie,
                        headers=get_market_action_headers(),
                        timeout=SEARCH_TIMEOUT_IN_SECONDS,
                    )
                else:
                    resp_data = requests.get(
                        actions_url,
                        params=action_req_data,
                        headers=get_market_action_headers(),
                        timeout=SEARCH_TIMEOUT_IN_SECONDS,
                    )
            except ConnectionError:
                resp_data = None

            if resp_data is not None and resp_data.ok:
                try:
                    parsed_result = resp_data.json()
                except ValueError:
                    parsed_result = None

                if isinstance(parsed_result, dict):
                    result = parse_market_action_search_results(parsed_result)

                if has_secured_cookie:
                    jar = get_jar(resp_data)
                    cookie = update_and_save_cookie_to_disk_if_values_changed(
                        cookie,
                        jar,
                    )

            if result is None:
                # Last resort: the search page embeds results in its SSR query cache.
                req_data = get_search_parameters(
                    start_index=start_index,
                    delta_index=page_delta,
                    tag_item_class_no=tag_item_class_no,
                    tag_drop_rate_str=tag_drop_rate_str,
                    rarity=rarity,
                )

                try:
                    if has_secured_cookie:
                        resp_data = requests.get(
                            get_steam_market_search_page_url(),
                            params=req_data,
                            cookies=cookie,
                            timeout=SEARCH_TIMEOUT_IN_SECONDS,
                        )
                    else:
                        resp_data = requests.get(
                            get_steam_market_search_page_url(),
                            params=req_data,
                            timeout=SEARCH_TIMEOUT_IN_SECONDS,
                        )
                except ConnectionError:
                    resp_data = None

                if resp_data is not None and resp_data.ok:
                    total_count, results_list = parse_search_results_from_html(
                        resp_data.text,
                    )
                    result = {"total_count": total_count, "results": results_list}

                    if has_secured_cookie:
                        jar = get_jar(resp_data)
                        cookie = update_and_save_cookie_to_disk_if_values_changed(
                            cookie,
                            jar,
                        )

        start_index += page_delta
        query_count += 1

        if result is not None:
            num_listings_based_on_latest_query = result.get("total_count")

            if num_listings_based_on_latest_query is None:
                # Avoid an infinite loop if the total count cannot be determined.
                break

            if num_listings is not None:
                num_listings = max(num_listings, num_listings_based_on_latest_query)
            else:
                num_listings = num_listings_based_on_latest_query

            listings: dict[str, dict] = {}
            for listing in result.get("results") or []:
                listing_hash = listing["hash_name"]
                listings[listing_hash] = {
                    "sell_listings": listing["sell_listings"],
                    "sell_price": listing["sell_price"],
                    "sell_price_text": listing["sell_price_text"],
                }

        else:
            status_code = resp_data.status_code if resp_data else None
            print(
                f"Wrong status code ({status_code}) for start_index = {start_index} after {query_count} queries.",
            )
            if status_code is None:
                continue

            break

        all_listings.update(listings)

    return all_listings


def download_all_listings(
    listing_output_file_name: str | None = None,
    url: str | None = None,
    tag_item_class_no: int | None = None,
    start_index: int = 0,
) -> bool:
    if listing_output_file_name is None:
        listing_output_file_name = get_listing_output_file_name()

    if not Path(listing_output_file_name).exists():
        all_listings = get_all_listings(
            url=url,
            tag_item_class_no=tag_item_class_no,
            start_index=start_index,
        )

        save_json(all_listings, listing_output_file_name)

    return True


def update_all_listings(
    listing_output_file_name: str | None = None,
    url: str | None = None,
    tag_item_class_no: int | None = None,
    tag_drop_rate_str: str | None = None,
    rarity: str | None = None,
    start_index: int = 0,
) -> bool:
    # Caveat: this is mostly useful if download_all_listings() failed in the middle of the process, and you want to
    # restart the process without risking losing anything, in case the process fails again.

    if listing_output_file_name is None:
        listing_output_file_name = get_listing_output_file_name()

    try:
        all_listings = load_all_listings(
            listing_output_file_name=listing_output_file_name,
        )
        print(f"Loading {len(all_listings)} listings from disk.")
    except FileNotFoundError:
        print("Downloading listings from scratch.")
        all_listings = None

    all_listings = get_all_listings(
        all_listings,
        url=url,
        tag_item_class_no=tag_item_class_no,
        tag_drop_rate_str=tag_drop_rate_str,
        rarity=rarity,
        start_index=start_index,
        listing_output_file_name=listing_output_file_name,
    )

    save_json(all_listings, listing_output_file_name)

    return True


def load_all_listings(listing_output_file_name: str | None = None) -> dict[str, dict]:
    if listing_output_file_name is None:
        listing_output_file_name = get_listing_output_file_name()

    try:
        all_listings = load_json(listing_output_file_name)
    except FileNotFoundError:
        print(
            f"File {listing_output_file_name} not found. Initializing listings with an empty dictionary.",
        )
        all_listings = {}

    return all_listings


if __name__ == "__main__":
    update_all_listings()
