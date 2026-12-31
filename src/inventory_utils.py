import argparse
from http import HTTPStatus
from pathlib import Path
from typing import Any

from src.api_utils import STEAM_ACCEPT_LANGUAGE
from src.creation_time_utils import (
    get_crafting_cooldown_duration_in_days,
    get_formatted_current_time,
    load_next_creation_time_data,
)
from src.exceptions import MissingCookieError
from src.http_utils import http_get, http_post, update_cookie_from_response
from src.json_utils import load_json, save_json
from src.personal_info import get_cookie_dict
from src.utils import (
    TIMEOUT_IN_SECONDS,
    convert_listing_hash_to_app_id,
    convert_listing_hash_to_app_name,
    get_data_folder,
    get_next_creation_time_file_name,
)


def get_my_steam_profile_id() -> str:
    return get_cookie_dict()["steamLoginSecure"].split("%7C")[0]


def get_steam_inventory_url(
    profile_id: str | None = None,
    app_id: str = "753",
    context_id: int = 6,
) -> str:
    if profile_id is None:
        profile_id = get_my_steam_profile_id()

    # References:
    # https://github.com/Alex7Kom/node-steam-tradeoffers/issues/114
    # https://dev.doctormckay.com/topic/332-identifying-steam-items/
    steam_inventory_url = (
        f"https://steamcommunity.com/profiles/{profile_id}/inventory/json/"
    )
    steam_inventory_url += f"{app_id}/{context_id}/"

    return steam_inventory_url


def get_steam_inventory_file_name(profile_id: str) -> str:
    return str(Path(get_data_folder()) / f"inventory_{profile_id}.json")


def load_steam_inventory_from_disk(
    profile_id: str | None = None,
) -> dict[str, Any] | None:
    if profile_id is None:
        profile_id = get_my_steam_profile_id()

    steam_inventory = None

    try:
        steam_inventory = load_json(get_steam_inventory_file_name(profile_id))
    except FileNotFoundError:
        steam_inventory = download_steam_inventory(profile_id, save_to_disk=True)

    return steam_inventory


def load_steam_inventory(
    profile_id: str | None = None,
    *,
    update_steam_inventory: bool = False,
) -> dict[str, Any] | None:
    if profile_id is None:
        profile_id = get_my_steam_profile_id()

    if update_steam_inventory:
        return download_steam_inventory(profile_id, save_to_disk=True)
    return load_steam_inventory_from_disk(profile_id)


def is_valid_steam_inventory(steam_inventory: Any) -> bool:
    return (
        isinstance(steam_inventory, dict)
        and isinstance(steam_inventory.get("rgDescriptions"), dict)
        and isinstance(steam_inventory.get("rgInventory"), dict)
    )


def download_steam_inventory(
    profile_id: str | None = None,
    *,
    save_to_disk: bool = True,
) -> dict[str, Any] | None:
    if profile_id is None:
        profile_id = get_my_steam_profile_id()

    cookie = get_cookie_dict()

    url = get_steam_inventory_url(profile_id=profile_id)

    resp_data = http_get(url, cookie=cookie, timeout=TIMEOUT_IN_SECONDS)
    cookie = update_cookie_from_response(cookie, resp_data)

    if resp_data.ok:
        try:
            steam_inventory = resp_data.json()
        except ValueError:
            steam_inventory = None

        if not is_valid_steam_inventory(steam_inventory):
            print(
                f"Inventory for profile {profile_id} returned an unexpected response."
            )
            steam_inventory = None
        elif save_to_disk:
            save_json(steam_inventory, get_steam_inventory_file_name(profile_id))
    else:
        status_code = resp_data.status_code
        print(
            f"Inventory for profile {profile_id} could not be loaded. Status code {status_code} was returned.",
        )
        steam_inventory = None

    return steam_inventory


def get_session_id(cookie: dict[str, str] | None = None) -> str:
    if cookie is None:
        cookie = get_cookie_dict()

    return cookie["sessionid"]


def get_steam_booster_pack_creation_url() -> str:
    return "https://steamcommunity.com/tradingcards/ajaxcreatebooster/"


def get_booster_pack_creation_parameters(
    app_id: str,
    session_id: str,
    *,
    is_marketable: bool = True,
) -> dict[str, str]:
    booster_pack_creation_parameters = {}

    tradability_preference = "1" if is_marketable else "3"

    booster_pack_creation_parameters["sessionid"] = session_id
    booster_pack_creation_parameters["appid"] = app_id
    booster_pack_creation_parameters["series"] = "1"
    booster_pack_creation_parameters["tradability_preference"] = tradability_preference

    return booster_pack_creation_parameters


def is_booster_pack_creation_successful(
    result: dict[str, Any] | None,
) -> bool:
    if result is None:
        return False

    purchase_result = result.get("purchase_result")
    return isinstance(purchase_result, dict) and purchase_result.get("success") == 1


def create_booster_pack(
    app_id: str,
    *,
    is_marketable: bool = True,
    verbose: bool = True,
) -> dict[str, Any] | None:
    cookie = get_cookie_dict()
    has_secured_cookie = bool(len(cookie) > 0)

    if not has_secured_cookie:
        error_message = "A secured Steam cookie is required for this operation."
        raise MissingCookieError(error_message)

    session_id = get_session_id(cookie=cookie)

    url = get_steam_booster_pack_creation_url()
    req_data = get_booster_pack_creation_parameters(
        app_id=app_id,
        session_id=session_id,
        is_marketable=is_marketable,
    )

    resp_data = http_post(
        url,
        data=req_data,
        cookie=cookie,
        timeout=TIMEOUT_IN_SECONDS,
    )
    cookie = update_cookie_from_response(cookie, resp_data)

    result = None
    response_result = None
    if resp_data.ok:
        try:
            response_result = resp_data.json()
        except ValueError:
            response_result = None

        if is_booster_pack_creation_successful(response_result):
            print(f"\n[appID = {app_id}] Booster pack successfully created.")
            result = response_result
        else:
            print(
                f"\n[appID = {app_id}] Booster pack not created: unexpected response."
            )
    else:
        status_code = resp_data.status_code
        # NB: 401 means "Unauthorized", which must have something to do with wrong/outdated credentials in the cookie.
        if status_code == HTTPStatus.INTERNAL_SERVER_ERROR:
            print(
                f"\n[appID = {app_id}] Booster pack not created, because a pack was created less than 24h ago.",
            )
        else:
            print(
                f"\n[appID = {app_id}] Booster pack not created, because of status code {status_code}.",
            )

    if verbose:
        print(response_result if resp_data.ok else result)

    return result


def get_steam_market_sell_url() -> str:
    return "https://steamcommunity.com/market/sellitem/"


def get_market_sell_parameters(
    asset_id: str,
    price_in_cents: int,  # this is the money which you, as the seller, will receive
    session_id: str,
) -> dict[str, str]:
    # To automatically determine asset ID, use retrieve_asset_id().
    return {
        "sessionid": session_id,
        "appid": "753",
        "contextid": "6",
        "assetid": asset_id,
        "amount": "1",
        "price": str(price_in_cents),
    }


def get_request_headers() -> dict[str, str]:
    # Reference: https://dev.doctormckay.com/topic/287-automatic-market-seller/

    return {
        "Origin": "https://steamcommunity.com",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:67.0) Gecko/20100101 Firefox/67.0",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Referer": "https://steamcommunity.com/my/inventory/",
        "Accept-Encoding": "gzip, deflate, br",
        "Accept-Language": STEAM_ACCEPT_LANGUAGE,
    }


def sell_booster_pack(
    asset_id: str,
    price_in_cents: int,  # this is the money which you, as the seller, will receive
    *,
    verbose: bool = True,
) -> dict[str, Any] | None:
    cookie = get_cookie_dict()
    has_secured_cookie = bool(len(cookie) > 0)

    if not has_secured_cookie:
        error_message = "A secured Steam cookie is required for this operation."
        raise MissingCookieError(error_message)

    session_id = get_session_id(cookie=cookie)

    # Format the price (in cents) as an integer before sending a request to Steam API
    # Otherwise, a price like 18.0 would still work, but a price like 14.000000000000002 would return status code 400.
    price_in_cents = round(price_in_cents)

    url = get_steam_market_sell_url()
    req_data = get_market_sell_parameters(
        asset_id=asset_id,
        price_in_cents=price_in_cents,
        session_id=session_id,
    )

    resp_data = http_post(
        url,
        headers=get_request_headers(),
        data=req_data,
        cookie=cookie,
        timeout=TIMEOUT_IN_SECONDS,
    )
    cookie = update_cookie_from_response(cookie, resp_data)

    result = None
    if resp_data.ok:
        try:
            response_result = resp_data.json()
        except ValueError:
            response_result = None

        if isinstance(response_result, dict):
            result = response_result

        if result is not None and result.get("success"):
            if result.get("requires_confirmation"):
                print(
                    f"Booster pack {asset_id} listed for {price_in_cents} cents; confirmation is required.",
                )
            else:
                print(
                    f"Booster pack {asset_id} listed for {price_in_cents} cents.",
                )
        else:
            print(
                f"Booster pack {asset_id} not listed for {price_in_cents} cents, despite OK status code.",
            )
    else:
        status_code = resp_data.status_code
        # NB: 400 means "Bad Request".
        print(
            f"Booster pack {asset_id} not listed for {price_in_cents} cents. Status code {status_code} was returned.",
        )

    if verbose:
        print(result)

    return result


def _is_marketable(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true"}

    return value is True or value == 1


def find_asset_ids_for_listing(
    listing_hash: str,
    steam_inventory: dict[str, Any] | None,
    *,
    focus_on_marketable_items: bool = True,
    excluded_asset_ids: set[str] | None = None,
) -> list[str]:
    if steam_inventory is None or not is_valid_steam_inventory(steam_inventory):
        return []

    descriptions = steam_inventory["rgDescriptions"]
    inventory = steam_inventory["rgInventory"]
    description_marketability: dict[tuple[str, str], bool] = {}
    conflicted_descriptions: set[tuple[str, str]] = set()

    for description in descriptions.values():
        if not isinstance(description, dict):
            continue
        if description.get("market_hash_name") != listing_hash:
            continue

        class_id = description.get("classid")
        instance_id = description.get("instanceid")
        if class_id is None or instance_id is None:
            continue

        key = (str(class_id), str(instance_id))
        marketable = _is_marketable(description.get("marketable"))
        if (
            key in description_marketability
            and description_marketability[key] != marketable
        ):
            conflicted_descriptions.add(key)
        else:
            description_marketability[key] = marketable

    excluded = excluded_asset_ids or set()
    candidates = []
    for asset in inventory.values():
        if not isinstance(asset, dict):
            continue

        asset_id = asset.get("id")
        class_id = asset.get("classid")
        instance_id = asset.get("instanceid")
        if asset_id is None or class_id is None or instance_id is None:
            continue

        asset_id = str(asset_id)
        key = (str(class_id), str(instance_id))
        if asset_id in excluded or key in conflicted_descriptions:
            continue
        if key not in description_marketability:
            continue
        if focus_on_marketable_items and not description_marketability[key]:
            continue

        candidates.append(asset_id)

    return sorted(set(candidates))


def retrieve_asset_id(
    listing_hash: str,
    steam_inventory: dict[str, Any] | None = None,
    *,
    focus_on_marketable_items: bool = True,
    profile_id: str | None = None,
    verbose: bool = True,
) -> str | None:
    if steam_inventory is None:
        steam_inventory = load_steam_inventory(profile_id=profile_id)

    candidates = find_asset_ids_for_listing(
        listing_hash,
        steam_inventory,
        focus_on_marketable_items=focus_on_marketable_items,
    )
    if len(candidates) == 1:
        return candidates[0]

    if verbose:
        reason = (
            "no eligible asset ID"
            if not candidates
            else f"{len(candidates)} eligible asset IDs"
        )
        print(f"Skipping {listing_hash}: {reason}.")

    return None


def find_new_asset_ids_for_listings(
    listing_hashes: list[str],
    inventory_before: dict[str, Any] | None,
    inventory_after: dict[str, Any] | None,
    *,
    focus_on_marketable_items: bool = True,
) -> dict[str, str]:
    if not is_valid_steam_inventory(inventory_before) or not is_valid_steam_inventory(
        inventory_after,
    ):
        return {}

    new_asset_ids = {}
    for listing_hash in listing_hashes:
        before_ids = set(
            find_asset_ids_for_listing(
                listing_hash,
                inventory_before,
                focus_on_marketable_items=focus_on_marketable_items,
            ),
        )
        after_ids = set(
            find_asset_ids_for_listing(
                listing_hash,
                inventory_after,
                focus_on_marketable_items=focus_on_marketable_items,
            ),
        )
        new_ids = sorted(after_ids - before_ids)
        if len(new_ids) == 1:
            new_asset_ids[listing_hash] = new_ids[0]

    return new_asset_ids


def create_booster_packs_for_batch(listing_hashes: list[str]) -> dict[str, dict | None]:
    results = {}

    for listing_hash in listing_hashes:
        app_id = convert_listing_hash_to_app_id(listing_hash)
        result = create_booster_pack(app_id=app_id)

        results[listing_hash] = result

    return results


def sell_booster_packs_for_batch(
    price_dict_for_listing_hashes: dict[str, int],
    *,
    update_steam_inventory: bool = True,
    focus_on_marketable_items: bool = True,
    profile_id: str | None = None,
    asset_ids_by_listing_hash: dict[str, str] | None = None,
    steam_inventory: dict[str, Any] | None = None,
) -> dict[str, dict | None]:
    results: dict[str, dict | None] = {}
    if steam_inventory is None:
        steam_inventory = load_steam_inventory(
            profile_id=profile_id,
            update_steam_inventory=update_steam_inventory,
        )

    unavailable_asset_ids: set[str] = set()
    for listing_hash, price_in_cents in price_dict_for_listing_hashes.items():
        candidates = find_asset_ids_for_listing(
            listing_hash,
            steam_inventory,
            focus_on_marketable_items=focus_on_marketable_items,
            excluded_asset_ids=unavailable_asset_ids,
        )

        if asset_ids_by_listing_hash is not None:
            asset_id = asset_ids_by_listing_hash.get(listing_hash)
            if asset_id is None:
                print(f"Skipping sale for {listing_hash}: no unique new asset ID.")
                results[listing_hash] = None
                continue
            if asset_id not in candidates:
                print(
                    f"Skipping sale for {listing_hash}: asset ID {asset_id} is not eligible.",
                )
                results[listing_hash] = None
                continue
        else:
            if len(candidates) != 1:
                print(
                    f"Skipping sale for {listing_hash}: expected one eligible asset ID, found {len(candidates)}.",
                )
                results[listing_hash] = None
                continue
            asset_id = candidates[0]

        result = sell_booster_pack(asset_id=asset_id, price_in_cents=price_in_cents)
        results[listing_hash] = result
        if result is not None and result.get("success"):
            unavailable_asset_ids.add(asset_id)

    return results


def create_then_sell_booster_packs_for_batch(
    price_dict_for_listing_hashes: dict[str, int],
    *,
    update_steam_inventory: bool = True,
    focus_on_marketable_items: bool = True,
    profile_id: str | None = None,
) -> tuple[dict[str, dict | None], dict[str, dict | None]]:
    listing_hashes = list(price_dict_for_listing_hashes)
    inventory_before = (
        load_steam_inventory(
            profile_id=profile_id,
            update_steam_inventory=update_steam_inventory,
        )
        if listing_hashes
        else None
    )

    creation_results = create_booster_packs_for_batch(listing_hashes)
    successful_prices = {
        listing_hash: price_in_cents
        for listing_hash, price_in_cents in price_dict_for_listing_hashes.items()
        if is_booster_pack_creation_successful(creation_results.get(listing_hash))
    }

    if not successful_prices:
        sale_results = {}
    else:
        inventory_after = load_steam_inventory(
            profile_id=profile_id,
            update_steam_inventory=True,
        )
        if not is_valid_steam_inventory(
            inventory_before,
        ) or not is_valid_steam_inventory(inventory_after):
            print("Skipping sales: valid before and after inventories are required.")
            sale_results = dict.fromkeys(successful_prices)
        else:
            asset_ids_by_listing_hash = find_new_asset_ids_for_listings(
                list(successful_prices),
                inventory_before,
                inventory_after,
                focus_on_marketable_items=focus_on_marketable_items,
            )
            sale_results = sell_booster_packs_for_batch(
                successful_prices,
                update_steam_inventory=update_steam_inventory,
                focus_on_marketable_items=focus_on_marketable_items,
                profile_id=profile_id,
                asset_ids_by_listing_hash=asset_ids_by_listing_hash,
                steam_inventory=inventory_after,
            )

    update_and_save_next_creation_times(creation_results)

    return creation_results, sale_results


def update_and_save_next_creation_times(
    creation_results: dict[str, dict | None],
    *,
    verbose: bool = True,
    next_creation_time_file_name: str | None = None,
) -> dict[str, str]:
    if next_creation_time_file_name is None:
        next_creation_time_file_name = get_next_creation_time_file_name()

    next_creation_times = load_next_creation_time_data(next_creation_time_file_name)

    delay_in_days = get_crafting_cooldown_duration_in_days()
    formatted_next_creation_time = get_formatted_current_time(
        delay_in_days=delay_in_days,
    )

    save_to_disk = False
    is_first_displayed_line = True

    for listing_hash, result in creation_results.items():
        if is_booster_pack_creation_successful(result):
            app_id = convert_listing_hash_to_app_id(listing_hash)
            next_creation_times[app_id] = formatted_next_creation_time

            save_to_disk = True

            if verbose:
                # Print an empty line the first time, to clearly separate the block from what was previously displayed.
                if is_first_displayed_line:
                    print()
                    is_first_displayed_line = False

                app_name = convert_listing_hash_to_app_name(listing_hash)
                print(
                    f"Saving the next creation time ({formatted_next_creation_time}) for {app_name} (appID = {app_id}) to disk.",
                )

    if save_to_disk:
        save_json(next_creation_times, next_creation_time_file_name)

    return next_creation_times


def main(*, is_a_simulation: bool = True) -> None:
    listing_hash = "292030-The Witcher 3: Wild Hunt Booster Pack"
    price_in_cents = 23  # this is the money which you, as the seller, will receive

    price_dict_for_listing_hashes = {listing_hash: price_in_cents}

    if is_a_simulation:
        print(
            f"Dry-run: would create and sell {listing_hash} for {price_in_cents} cents.",
        )
        return

    _creation_results, _sale_results = create_then_sell_booster_packs_for_batch(
        price_dict_for_listing_hashes,
    )


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create and sell one booster pack; dry-run by default.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--create-then-sell-booster-pack",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="opt in to a real booster pack creation and market sale",
    )
    return parser


def cli(argv: list[str] | None = None) -> None:
    args = build_argument_parser().parse_args(argv)
    main(is_a_simulation=not args.create_then_sell_booster_pack)


if __name__ == "__main__":
    cli()
