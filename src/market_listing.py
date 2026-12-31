# Objective: retrieve i) the item name id of a listing, and ii) whether a *crafted* item would really be marketable.
import time
from collections.abc import Callable
from http import HTTPStatus

import requests
from bs4 import BeautifulSoup

from src.api_utils import STEAM_CURRENCY_CODE, get_rate_limits
from src.goo_utils import (
    get_goo_value_metadata_from_listing_details,
    is_cache_entry_fresh,
    parse_goo_value_action,
    parse_goo_value_metadata_from_html,
    parse_goo_value_metadata_from_script,
    parse_goo_value_metadata_from_ssr,
    validate_cache_ttl,
)
from src.http_utils import http_get, update_cookie_from_response
from src.json_utils import load_json, save_json
from src.market_search import load_all_listings
from src.market_types import ItemNameId, ListingDetails
from src.personal_info import get_cookie_dict
from src.rate_limit_utils import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_RETRY_BACKOFF_SECONDS,
    RateLimiter,
    get_retry_backoff,
    is_retryable_status,
    parse_retry_after,
    validate_retry_options,
)
from src.utils import (
    LISTING_TIMEOUT_IN_SECONDS,
    find_first_value_for_key,
    get_listing_details_output_file_name,
    parse_ssr_query_data,
)


def get_steam_market_listing_url(
    app_id: str | None = None,
    listing_hash: str | None = None,
    *,
    render_as_json: bool = True,
    replace_spaces: bool = False,
    replace_parenthesis: bool = False,
) -> str:
    if app_id is None:
        # AppID for the Steam Store. It is the same for all the booster packs.
        app_id = "753"

    if listing_hash is None:
        listing_hash = "511540-MoonQuest Booster Pack"

    # Fix listing hashes so that there is no special character '#' or '?', which would mess with URL query later on
    fixed_listing_hash = fix_app_name_for_url_query(listing_hash)

    if replace_spaces:
        # For Markdown compatibility, replaces the spaces from the str to be used in hyperlinks:
        fixed_listing_hash = fixed_listing_hash.replace(" ", "%20")

    if replace_parenthesis:
        # To fix links in PyCharm's display to listings of **foil** cards, which have '(Foil)' at the end of the url
        # ASCII Encoding Reference: https://www.w3schools.com/tags/ref_urlencode.ASP
        fixed_listing_hash = fixed_listing_hash.replace("(", "%28")
        fixed_listing_hash = fixed_listing_hash.replace(")", "%29")

    market_listing_url = (
        f"https://steamcommunity.com/market/listings/{app_id}/{fixed_listing_hash}/"
    )

    if render_as_json:
        market_listing_url += "render/"

    return market_listing_url


def get_listing_parameters() -> dict[str, str]:
    return {"currency": STEAM_CURRENCY_CODE}


def parse_item_type_no_from_script(last_script: str) -> int | None:
    metadata = parse_goo_value_metadata_from_script(last_script)
    return metadata["item_type"] if metadata is not None else None


def parse_marketability_from_script(last_script: str) -> bool | None:
    marketable_key = '"marketable":'

    try:
        is_marketable_index = last_script.index(marketable_key)
    except ValueError:
        is_marketable_index = None

    if is_marketable_index is not None:
        is_marketable_as_str = last_script[is_marketable_index + len(marketable_key)]

        is_marketable = bool(int(is_marketable_as_str) != 0)
    else:
        is_marketable = None

    return is_marketable


def parse_item_name_id_from_script(last_script: str) -> int | None:
    last_script_token = last_script.rsplit("(", maxsplit=1)[-1]

    item_nameid_str = last_script_token.split(");")[0]

    try:
        item_nameid = int(item_nameid_str)
    except ValueError:
        item_nameid = None

    return item_nameid


def parse_item_type_from_goo_link(goo_link: str) -> int | None:
    metadata = parse_goo_value_action(goo_link)
    return metadata["item_type"] if metadata is not None else None


def parse_item_name_id_from_ssr(
    html_doc: str,
    *,
    expected_listing_hash: str | None = None,
) -> tuple[int | None, bool | None, int | None]:
    # Since the 2026 redesign, listing pages embed their data as a dehydrated
    # react-query cache (window.SSR.renderContext.queryData) instead of calling
    # Market_LoadOrderSpread / declaring g_rgAssets in a script tag.
    query_data = parse_ssr_query_data(html_doc)

    if query_data is None:
        return None, None, None

    item_nameid_raw = find_first_value_for_key(query_data, "item_nameid")
    try:
        item_nameid = int(item_nameid_raw) if item_nameid_raw is not None else None
    except (TypeError, ValueError):
        item_nameid = None

    marketable_raw = find_first_value_for_key(query_data, "marketable")
    try:
        is_marketable = (
            bool(int(marketable_raw) != 0) if marketable_raw is not None else None
        )
    except (TypeError, ValueError):
        is_marketable = None

    metadata = parse_goo_value_metadata_from_ssr(
        html_doc,
        expected_listing_hash=expected_listing_hash,
    )
    item_type_no = metadata["item_type"] if metadata is not None else None

    return item_nameid, is_marketable, item_type_no


def parse_item_name_id(
    html_doc: str,
    *,
    expected_listing_hash: str | None = None,
) -> tuple[int | None, bool | None, int | None]:
    soup = BeautifulSoup(html_doc, "html.parser")
    scripts = soup.find_all("script")
    last_script = str(scripts[-1]) if scripts else ""

    item_nameid = parse_item_name_id_from_script(last_script)
    is_marketable = parse_marketability_from_script(last_script)

    ssr_item_nameid, ssr_is_marketable, _ = parse_item_name_id_from_ssr(
        html_doc,
        expected_listing_hash=expected_listing_hash,
    )
    if ssr_item_nameid is not None:
        item_nameid = ssr_item_nameid
    if ssr_is_marketable is not None:
        is_marketable = ssr_is_marketable

    metadata = parse_goo_value_metadata_from_html(
        html_doc,
        expected_listing_hash=expected_listing_hash,
    )
    item_type_no = metadata["item_type"] if metadata is not None else None

    return item_nameid, is_marketable, item_type_no


def get_listing_details_with_retry_info(
    listing_hash: str,
    cookie: dict[str, str] | None = None,
    *,
    render_as_json: bool = False,
    clock: Callable[[], float] | None = None,
) -> tuple[dict[str, ListingDetails], int, float | None]:
    listing_details: dict[str, ListingDetails] = {}

    url = get_steam_market_listing_url(
        listing_hash=listing_hash,
        render_as_json=render_as_json,
    )
    req_data = get_listing_parameters()

    if cookie is None:
        cookie = get_cookie_dict()

    resp_data = http_get(
        url,
        params=req_data,
        cookie=cookie,
        timeout=LISTING_TIMEOUT_IN_SECONDS,
    )
    cookie = update_cookie_from_response(cookie, resp_data)

    retry_after_header = resp_data.headers.get("Retry-After")
    now = (clock or time.time)() if retry_after_header is not None else None
    retry_after = parse_retry_after(retry_after_header, now=now)
    if resp_data.ok:
        html_doc = resp_data.text

        item_nameid, is_marketable, item_type_no = parse_item_name_id(
            html_doc,
            expected_listing_hash=listing_hash,
        )
        goo_metadata = parse_goo_value_metadata_from_html(
            html_doc,
            expected_listing_hash=listing_hash,
        )

        if item_nameid is None:
            print(f"Item name ID not found for {listing_hash}")

        if is_marketable is None:
            print(f"Marketable status not found for {listing_hash}")

        if item_type_no is None:
            print(f"Item type not found for {listing_hash}")

        listing_details[listing_hash] = {
            "item_nameid": item_nameid,
            "is_marketable": is_marketable,
            "item_type_no": item_type_no,
        }
        if goo_metadata is not None:
            listing_details[listing_hash].update(
                {
                    "item_type_no": goo_metadata["item_type"],
                    "goo_app_id": goo_metadata["app_id"],
                    "border_color_no": goo_metadata["border_color"],
                },
            )
            if goo_metadata.get("market_hash_name") is not None:
                listing_details[listing_hash]["market_hash_name"] = goo_metadata[
                    "market_hash_name"
                ]
            if goo_metadata.get("class_id") is not None:
                listing_details[listing_hash]["class_id"] = goo_metadata["class_id"]
            if goo_metadata.get("instance_id") is not None:
                listing_details[listing_hash]["instance_id"] = goo_metadata[
                    "instance_id"
                ]
            if goo_metadata.get("context_id") is not None:
                listing_details[listing_hash]["context_id"] = goo_metadata["context_id"]
            if goo_metadata.get("asset_id") is not None:
                listing_details[listing_hash]["asset_id"] = goo_metadata["asset_id"]

    status_code = resp_data.status_code
    return listing_details, status_code, retry_after


def get_listing_details(
    listing_hash: str,
    cookie: dict[str, str] | None = None,
    *,
    render_as_json: bool = False,
) -> tuple[dict[str, ListingDetails], int]:
    listing_details, status_code, _ = get_listing_details_with_retry_info(
        listing_hash,
        cookie,
        render_as_json=render_as_json,
    )
    return listing_details, status_code


def _has_complete_item_fields(listing_details: ListingDetails | None) -> bool:
    if listing_details is None:
        return False
    item_nameid = listing_details.get("item_nameid")
    is_marketable = listing_details.get("is_marketable")
    return type(item_nameid) is int and item_nameid > 0 and type(is_marketable) is bool


def _has_valid_goo_metadata(
    listing_hash: str,
    listing_details: ListingDetails | None,
) -> bool:
    return (
        get_goo_value_metadata_from_listing_details(
            listing_hash,
            listing_details,
        )
        is not None
    )


def _merge_refreshed_listing_details(
    listing_hash: str,
    previous: ListingDetails | None,
    fresh: ListingDetails | None,
    refresh_failures: set[str] | None,
) -> tuple[ListingDetails | None, bool]:
    if fresh is None:
        if refresh_failures is not None:
            refresh_failures.add(listing_hash)
        return previous, False

    previous_goo_valid = _has_valid_goo_metadata(listing_hash, previous)
    fresh_goo_valid = _has_valid_goo_metadata(listing_hash, fresh)
    previous_items_complete = _has_complete_item_fields(previous)
    fresh_items_complete = _has_complete_item_fields(fresh)
    if (previous_goo_valid and not fresh_goo_valid) or (
        previous_items_complete and not fresh_items_complete
    ):
        if refresh_failures is not None:
            refresh_failures.add(listing_hash)
        return previous, False

    return fresh, True


def get_listing_details_batch(
    listing_hashes: list[str] | dict[str, dict],
    all_listing_details: dict[str, ListingDetails] | None = None,
    *,
    save_to_disk: bool = True,
    listing_details_output_file_name: str | None = None,
    rate_limiter: RateLimiter | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
    record_freshness: bool = False,
    refresh_failures: set[str] | None = None,
) -> dict[str, ListingDetails]:
    validate_retry_options(max_retries, retry_backoff_seconds)
    if listing_details_output_file_name is None:
        listing_details_output_file_name = get_listing_details_output_file_name()

    cookie = get_cookie_dict()
    has_secured_cookie = bool(len(cookie) > 0)
    if rate_limiter is None:
        rate_limits = get_rate_limits(
            "market_listing",
            has_secured_cookie=has_secured_cookie,
        )
        rate_limiter = RateLimiter(rate_limits)

    if all_listing_details is None:
        all_listing_details = {}

    num_listings = len(listing_hashes)
    current_time = clock or time.time
    sleep_fn = sleep or time.sleep

    def save_temporary_data() -> None:
        if save_to_disk:
            save_json(all_listing_details, listing_details_output_file_name)

    with rate_limiter.cooldown_callback(save_temporary_data):
        for count, listing_hash in enumerate(listing_hashes):
            if (count + 1) % 100 == 0:
                print(f"[{count + 1}/{num_listings}]")

            previous = all_listing_details.get(listing_hash)
            for attempt in range(max_retries + 1):
                rate_limiter.before_query()
                try:
                    fresh_details, status_code, retry_after = (
                        get_listing_details_with_retry_info(
                            listing_hash=listing_hash,
                            cookie=cookie,
                            clock=clock,
                        )
                    )
                except requests.RequestException:
                    fresh_details, status_code, retry_after = {}, None, None
                except (ValueError, TypeError, KeyError, IndexError):
                    fresh_details, status_code, retry_after = {}, HTTPStatus.OK, None

                if status_code == HTTPStatus.OK:
                    fresh = fresh_details.get(listing_hash)
                    merged, used_fresh = _merge_refreshed_listing_details(
                        listing_hash,
                        previous,
                        fresh,
                        refresh_failures,
                    )
                    if merged is not None:
                        if (
                            used_fresh
                            and record_freshness
                            and fresh is not None
                            and (
                                _has_complete_item_fields(fresh)
                                or _has_valid_goo_metadata(listing_hash, fresh)
                            )
                        ):
                            fresh["fetched_at"] = current_time()
                        all_listing_details[listing_hash] = merged
                    break

                if is_retryable_status(status_code) and attempt < max_retries:
                    sleep_fn(
                        get_retry_backoff(
                            attempt,
                            retry_backoff_seconds,
                            retry_after_seconds=retry_after,
                        ),
                    )
                    continue

                print(
                    f"Wrong status code ({status_code}) for {listing_hash} after {rate_limiter.query_count} queries.",
                )
                if refresh_failures is not None:
                    refresh_failures.add(listing_hash)
                break

    if save_to_disk:
        save_json(all_listing_details, listing_details_output_file_name)

    return all_listing_details


def update_all_listing_details(
    listing_hashes: list[str] | dict[str, dict] | None = None,
    listing_details_output_file_name: str | None = None,
    *,
    rate_limiter: RateLimiter | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
    record_freshness: bool = False,
    refresh_failures: set[str] | None = None,
) -> dict[str, ListingDetails]:
    # Caveat: this is mostly useful if download_all_listing_details() failed in the middle of the process, and you want
    # to restart the process without risking losing anything, in case the process fails again.

    if listing_details_output_file_name is None:
        listing_details_output_file_name = get_listing_details_output_file_name()

    try:
        all_listing_details = load_json(listing_details_output_file_name)
        print(f"Loading {len(all_listing_details)} listing details from disk.")
    except FileNotFoundError:
        print("Downloading listing details from scratch.")
        all_listing_details = None

    if listing_hashes is None:
        all_listings = load_all_listings()
        listing_hashes = list(all_listings.keys())

    return get_listing_details_batch(
        listing_hashes,
        all_listing_details,
        save_to_disk=True,
        listing_details_output_file_name=listing_details_output_file_name,
        rate_limiter=rate_limiter,
        max_retries=max_retries,
        retry_backoff_seconds=retry_backoff_seconds,
        clock=clock,
        sleep=sleep,
        record_freshness=record_freshness,
        refresh_failures=refresh_failures,
    )


def load_all_listing_details(
    listing_details_output_file_name: str | None = None,
) -> dict[str, ListingDetails]:
    if listing_details_output_file_name is None:
        listing_details_output_file_name = get_listing_details_output_file_name()

    return load_json(listing_details_output_file_name)


def fix_app_name_for_url_query(app_name: str) -> str:
    app_name = app_name.replace("%", "%25")
    app_name = app_name.replace("#", "%23")
    app_name = app_name.replace("?", "%3F")
    return app_name.replace(":", "%3A")


def get_item_nameid(
    listing_hash: str,
    listing_details_output_file_name: str | None = None,
) -> int | None:
    if listing_details_output_file_name is None:
        listing_details_output_file_name = get_listing_details_output_file_name()

    try:
        listing_details = load_json(listing_details_output_file_name)

        item_nameid = listing_details[listing_hash]["item_nameid"]
    except (FileNotFoundError, KeyError):
        listing_details = update_all_listing_details(
            listing_hashes=[listing_hash],
            listing_details_output_file_name=listing_details_output_file_name,
        )
        details = listing_details.get(listing_hash)
        item_nameid = details.get("item_nameid") if details is not None else None

    return item_nameid


def get_item_nameid_batch(
    listing_hashes: list[str] | dict[str, dict],
    listing_details_output_file_name: str | None = None,
    listing_hashes_to_forcefully_process: list[str] | None = None,
    *,
    require_goo_metadata: bool = False,
    force_goo_metadata_refresh: bool = False,
    cache_ttl_seconds: float | None = None,
    rate_limiter: RateLimiter | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
    refresh_failures: set[str] | None = None,
) -> dict[str, ItemNameId]:
    validate_cache_ttl(cache_ttl_seconds)
    validate_retry_options(max_retries, retry_backoff_seconds)
    if listing_hashes_to_forcefully_process is None:
        listing_hashes_to_forcefully_process = []

    if listing_details_output_file_name is None:
        listing_details_output_file_name = get_listing_details_output_file_name()

    current_time = clock or time.time
    now = current_time() if cache_ttl_seconds is not None else None

    def update_details(
        hashes: list[str] | dict[str, dict],
    ) -> dict[str, ListingDetails]:
        return update_all_listing_details(
            listing_hashes=hashes,
            listing_details_output_file_name=listing_details_output_file_name,
            rate_limiter=rate_limiter,
            max_retries=max_retries,
            retry_backoff_seconds=retry_backoff_seconds,
            clock=clock,
            sleep=sleep,
            record_freshness=cache_ttl_seconds is not None,
            refresh_failures=refresh_failures,
        )

    try:
        listing_details = load_json(listing_details_output_file_name)

        item_nameids: dict[str, ItemNameId] = {}
        listing_hashes_to_process = []
        for listing_hash in listing_hashes:
            item_nameids[listing_hash] = {}
            details = listing_details.get(listing_hash)
            if details is None:
                listing_hashes_to_process.append(listing_hash)
                continue

            item_nameid = details.get("item_nameid")
            is_marketable = details.get("is_marketable")
            item_nameids[listing_hash]["item_nameid"] = item_nameid
            item_nameids[listing_hash]["is_marketable"] = is_marketable
            if item_nameid is None or is_marketable is None:
                listing_hashes_to_process.append(listing_hash)
            if (
                require_goo_metadata
                and get_goo_value_metadata_from_listing_details(
                    listing_hash,
                    details,
                )
                is None
            ):
                listing_hashes_to_process.append(listing_hash)
            if now is not None and not is_cache_entry_fresh(
                details.get("fetched_at"),
                cache_ttl_seconds,
                now,
            ):
                listing_hashes_to_process.append(listing_hash)

        listing_hashes_to_process += listing_hashes_to_forcefully_process
        if force_goo_metadata_refresh:
            listing_hashes_to_process += list(listing_hashes)
        listing_hashes_to_process = list(dict.fromkeys(listing_hashes_to_process))

        if listing_hashes_to_process:
            listing_details = update_details(listing_hashes_to_process.copy())

            for listing_hash in listing_hashes_to_process:
                if listing_hash not in item_nameids:
                    item_nameids[listing_hash] = {}

                details = listing_details.get(listing_hash)
                item_nameids[listing_hash]["item_nameid"] = (
                    details.get("item_nameid") if details is not None else None
                )
                item_nameids[listing_hash]["is_marketable"] = (
                    details.get("is_marketable") if details is not None else None
                )

    except FileNotFoundError:
        listing_details = update_details(listing_hashes)

        item_nameids = {}
        for listing_hash in listing_hashes:
            details = listing_details.get(listing_hash)
            item_nameids[listing_hash] = {
                "item_nameid": details.get("item_nameid")
                if details is not None
                else None,
                "is_marketable": (
                    details.get("is_marketable") if details is not None else None
                ),
            }

    return item_nameids


def update_marketability_status(
    few_selected_listing_hashes: list[str],
) -> dict[str, ItemNameId]:
    return get_item_nameid_batch(
        listing_hashes=[],
        listing_hashes_to_forcefully_process=few_selected_listing_hashes,
    )


def main() -> bool:
    listing_hashes = [
        "268830-Doctor Who%3A The Adventure Games Booster Pack",
        "290970-1849 Booster Pack",
        "753-Sack of Gems",
        "511540-MoonQuest Booster Pack",
        # The item name ID will not be retrieved for the following two listing hashes due to special characters:
        "614910-#monstercakes Booster Pack",
        "505730-Holy Potatoes! We’re in Space?! Booster Pack",
        # This fixes the aforementioned issue:
        "614910-%23monstercakes Booster Pack",
        "505730-Holy Potatoes! We’re in Space%3F! Booster Pack",
    ]

    update_all_listing_details(listing_hashes)

    return True


if __name__ == "__main__":
    main()
