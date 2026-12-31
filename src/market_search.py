# Objective: retrieve all the listings of 'Booster Packs' on the Steam Market,
#            along with the sell price, and the volume available at this price.

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final, cast

import requests
from requests.exceptions import ConnectionError

from src.api_utils import STEAM_CURRENCY_NUMERIC_CODE, get_rate_limits
from src.exceptions import MaxConsecutiveFailuresError, UnexpectedResponseError
from src.http_utils import http_get, update_cookie_from_response
from src.json_utils import load_json, save_json
from src.market_types import SearchResultItem, SearchResults
from src.personal_info import get_cookie_dict
from src.rate_limit_utils import RateLimiter
from src.tag_utils import get_tag_drop_rate_str
from src.utils import (
    SEARCH_TIMEOUT_IN_SECONDS,
    find_first_value_for_key,
    get_listing_output_file_name,
    iter_json_values,
    parse_ssr_query_data,
)

MAX_CONSECUTIVE_FAILURES: Final[int] = 5


def get_steam_market_search_url() -> str:
    # Legacy JSON route; dead (404) since the 2026 market redesign.
    return "https://steamcommunity.com/market/search/render/"


def get_steam_market_search_page_url() -> str:
    return "https://steamcommunity.com/market/search/"


def parse_search_results_from_html(
    html_doc: str,
) -> tuple[int | None, list[SearchResultItem]]:
    # The redesigned search page embeds its results in the SSR query cache.
    query_data = parse_ssr_query_data(html_doc)

    if query_data is None:
        return None, []

    # Normalize raw entries to the legacy search/render shape, with defaults for
    # missing keys, so that downstream consumers can rely on these fields.
    results: list[SearchResultItem] = [
        {
            "hash_name": value["hash_name"],
            "sell_listings": value.get("sell_listings"),
            "sell_price": value.get("sell_price", -1),
            "sell_price_text": value.get("sell_price_text"),
        }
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
        "price": {"eCurrency": STEAM_CURRENCY_NUMERIC_CODE},
        "sort": "name",
        "start": start_index,
        "strQuery": "",
    }

    return {"q": "Search", "qp": json.dumps([qp_payload])}


def parse_price_text_to_cents(price_text: str | None) -> int:
    if not price_text:
        return -1

    # Remove spaces (including non-breaking ones) used as thousands separators.
    cleaned_text = price_text.replace(" ", "").replace("\xa0", "").replace("\u202f", "")

    match = re.search(r"\d[\d.,]*", cleaned_text)
    if match is None:
        return -1

    raw_price = match.group(0)

    if "," in raw_price and "." in raw_price:
        # Both separators are present: the rightmost one is the decimal separator.
        if raw_price.rfind(",") > raw_price.rfind("."):
            # European format, e.g. "1.000,00" -> "1000.00"
            raw_price = raw_price.replace(".", "").replace(",", ".")
        else:
            # US format, e.g. "1,000.00" -> "1000.00"
            raw_price = raw_price.replace(",", "")
    elif "," in raw_price or "." in raw_price:
        separator = "," if "," in raw_price else "."
        parts = raw_price.split(separator)
        if all(len(part) == 3 for part in parts[1:]):
            # Steam prices have at most 2 decimal digits: groups of 3 digits
            # after a separator are thousands separators, e.g. "1,000" or "1.000".
            raw_price = "".join(parts)
        else:
            # Decimal separator, e.g. "0,98" -> "0.98"
            raw_price = parts[0] + "." + ".".join(parts[1:])

    if "." in raw_price:
        integer_part, _, fractional_part = raw_price.partition(".")
        fractional_part = (fractional_part + "00")[:2]
        return int(integer_part) * 100 + int(fractional_part)

    # Whole units, e.g. "5€" -> 500 cents
    return int(raw_price) * 100


def parse_market_action_search_results(
    result: Mapping[str, Any],
) -> SearchResults:
    # Normalize the /market/actions?q=Search response to the legacy search/render shape:
    # {"total_count": ..., "results": [{"hash_name", "sell_listings", "sell_price", "sell_price_text"}]}
    payload = result.get("data", result)
    if not isinstance(payload, dict):
        payload = {}

    listings: list[SearchResultItem] = []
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


def parse_json_response(
    resp_data: requests.Response,
) -> SearchResults | None:
    try:
        parsed_result = resp_data.json()
    except ValueError:
        return None

    return (
        cast("SearchResults", parsed_result)
        if isinstance(parsed_result, dict)
        else None
    )


def parse_actions_response(
    resp_data: requests.Response,
) -> SearchResults | None:
    parsed_result = parse_json_response(resp_data)

    if parsed_result is None:
        return None

    return parse_market_action_search_results(parsed_result)


def parse_ssr_response(
    resp_data: requests.Response,
) -> SearchResults | None:
    total_count, results_list = parse_search_results_from_html(resp_data.text)

    return {"total_count": total_count, "results": results_list}


def fetch_search_route(
    url: str,
    req_data: dict[str, str],
    *,
    cookie: dict[str, str],
    headers: dict[str, str] | None = None,
    parse_response: Callable[[requests.Response], SearchResults | None],
) -> tuple[SearchResults | None, dict[str, str], int | None]:
    # Fetch one search route. Returns (result, updated_cookie, status_code),
    # where result is None if the route failed for this page.
    try:
        resp_data = http_get(
            url,
            params=req_data,
            cookie=cookie,
            headers=headers,
            timeout=SEARCH_TIMEOUT_IN_SECONDS,
        )
    except ConnectionError:
        return None, cookie, None

    cookie = update_cookie_from_response(cookie, resp_data)

    if not resp_data.ok:
        return None, cookie, resp_data.status_code

    return parse_response(resp_data), cookie, resp_data.status_code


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

    def save_temporary_data() -> None:
        if listing_output_file_name:
            print(f"Saving temporary data to {listing_output_file_name}.")
            save_json(all_listings, listing_output_file_name)

    rate_limiter = RateLimiter(rate_limits, on_cooldown=save_temporary_data)
    consecutive_failures = 0
    delta_index = 100

    # /market/search/render is dead (404) since the 2026 market redesign:
    # fall back to /market/actions?q=Search (queryAction), then to the SSR search page.
    use_market_actions = False

    while (num_listings is None) or (start_index < num_listings):
        if num_listings is not None:
            print(f"[{start_index}/{num_listings}]")

        result: SearchResults | None = None
        status_code: int | None = None
        page_delta = delta_index

        if not use_market_actions:
            req_data = get_search_parameters(
                start_index=start_index,
                delta_index=delta_index,
                tag_item_class_no=tag_item_class_no,
                tag_drop_rate_str=tag_drop_rate_str,
                rarity=rarity,
            )

            rate_limiter.before_query()
            result, cookie, status_code = fetch_search_route(
                url,
                req_data,
                cookie=cookie,
                parse_response=parse_json_response,
            )

            if result is None:
                # Legacy render route is dead: switch to the queryAction route.
                use_market_actions = True

        if use_market_actions and result is None:
            page_delta = MARKET_ACTIONS_SEARCH_PAGE_SIZE

            action_req_data = get_market_action_search_parameters(
                start_index=start_index,
                tag_item_class_no=tag_item_class_no,
                tag_drop_rate_str=tag_drop_rate_str,
                rarity=rarity,
            )

            rate_limiter.before_query()
            result, cookie, status_code = fetch_search_route(
                get_steam_market_actions_url(),
                action_req_data,
                cookie=cookie,
                headers=get_market_action_headers(),
                parse_response=parse_actions_response,
            )

        if use_market_actions and result is None:
            # Last resort: the search page embeds results in its SSR query cache.
            req_data = get_search_parameters(
                start_index=start_index,
                delta_index=page_delta,
                tag_item_class_no=tag_item_class_no,
                tag_drop_rate_str=tag_drop_rate_str,
                rarity=rarity,
            )

            rate_limiter.before_query()
            result, cookie, status_code = fetch_search_route(
                get_steam_market_search_page_url(),
                req_data,
                cookie=cookie,
                parse_response=parse_ssr_response,
            )

        if result is None:
            # Retry the same page: advancing start_index here would skip listings.
            consecutive_failures += 1
            print(
                f"Request failed (status code {status_code}) for start_index = {start_index} "
                f"after {rate_limiter.query_count} queries (consecutive failures: {consecutive_failures}).",
            )

            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                error_message = (
                    f"Aborting after {consecutive_failures} consecutive failures "
                    f"(last status code: {status_code})."
                )
                raise MaxConsecutiveFailuresError(error_message)

            continue

        consecutive_failures = 0

        num_listings_based_on_latest_query = result.get("total_count")

        if num_listings_based_on_latest_query is None:
            error_message = "Market search response is missing total_count."
            raise UnexpectedResponseError(error_message)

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

        all_listings.update(listings)

        start_index += page_delta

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
