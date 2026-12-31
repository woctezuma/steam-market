from decimal import Decimal

from src.api_utils import CURRENCY_SYMBOL, get_rate_limits
from src.goo_utils import (
    get_goo_cache_key,
    get_goo_value_metadata_from_listing_details,
    is_valid_goo_value,
    parse_goo_cache_key,
    parse_goo_value_response,
    validate_goo_value_metadata,
)
from src.http_utils import http_get, update_cookie_from_response
from src.json_utils import load_json, save_json
from src.market_gamble_utils import update_all_listings_for_foil_cards
from src.market_listing import (
    get_steam_market_listing_url,
    load_all_listing_details,
    update_all_listing_details,
)
from src.market_search import load_all_listings
from src.market_types import GooValueMetadata, ListingDetails
from src.personal_info import get_cookie_dict
from src.rate_limit_utils import RateLimiter
from src.sack_of_gems import get_num_gems_per_sack_of_gems, load_sack_of_gems_price
from src.utils import (
    TIMEOUT_IN_SECONDS,
    convert_listing_hash_to_app_id,
    get_bullet_point_for_display,
    get_goo_details_file_name_for_foil_cards,
    get_listing_details_output_file_name_for_foil_cards,
    get_listing_output_file_name_for_foil_cards,
)


def get_steam_goo_value_url() -> str:
    return "https://steamcommunity.com/auction/ajaxgetgoovalueforitemtype/"


def _load_listing_details(
    all_listing_details: dict[str, ListingDetails] | None,
    listing_details_output_file_name: str | None,
) -> dict[str, ListingDetails]:
    if all_listing_details is not None:
        return all_listing_details
    if listing_details_output_file_name is None:
        listing_details_output_file_name = (
            get_listing_details_output_file_name_for_foil_cards()
        )
    try:
        return load_all_listing_details(
            listing_details_output_file_name=listing_details_output_file_name,
        )
    except FileNotFoundError:
        return {}


def get_goo_value_metadata_for_listing(
    listing_hash: str,
    all_listing_details: dict[str, ListingDetails] | None = None,
    listing_details_output_file_name: str | None = None,
) -> GooValueMetadata | None:
    listing_details = _load_listing_details(
        all_listing_details,
        listing_details_output_file_name,
    )
    return get_goo_value_metadata_from_listing_details(
        listing_hash,
        listing_details.get(listing_hash),
    )


def get_item_type_no_for_trading_cards(
    listing_hash: str | None = None,
    all_listing_details: dict[str, ListingDetails] | None = None,
    listing_details_output_file_name: str | None = None,
    *,
    verbose: bool = True,
) -> int | None:
    if listing_hash is None:
        return None

    should_update = (
        all_listing_details is None or listing_hash not in all_listing_details
    )
    metadata = get_goo_value_metadata_for_listing(
        listing_hash,
        all_listing_details,
        listing_details_output_file_name,
    )
    if metadata is None and should_update:
        if listing_details_output_file_name is None:
            listing_details_output_file_name = (
                get_listing_details_output_file_name_for_foil_cards()
            )
        updated_details = update_all_listing_details(
            listing_hashes=[listing_hash],
            listing_details_output_file_name=listing_details_output_file_name,
        )
        metadata = get_goo_value_metadata_from_listing_details(
            listing_hash,
            updated_details.get(listing_hash),
        )

    if verbose and metadata is not None:
        print(f"Retrieving item type {metadata['item_type']} for {listing_hash}.")

    return metadata["item_type"] if metadata is not None else None


def get_border_color_no_for_trading_cards(*, is_foil: bool = False) -> int:
    return 1 if is_foil else 0


def get_steam_goo_value_parameters(
    app_id: str,
    item_type: int | None = None,
    listing_hash: str | None = None,
    *,
    border_color: int | None = None,
    is_foil: bool | None = None,
    all_listing_details: dict[str, ListingDetails] | None = None,
    verbose: bool = True,
) -> dict[str, str | int | None]:
    if listing_hash is not None:
        metadata = get_goo_value_metadata_for_listing(
            listing_hash,
            all_listing_details,
        )
        if metadata is None or metadata["app_id"] != app_id:
            if verbose:
                print(f"Validated goo metadata not found for {listing_hash}.")
            return {"appid": app_id, "item_type": None, "border_color": None}
        if item_type is not None and item_type != metadata["item_type"]:
            return {"appid": app_id, "item_type": None, "border_color": None}
        if border_color is not None and border_color != metadata["border_color"]:
            return {"appid": app_id, "item_type": None, "border_color": None}
        item_type = metadata["item_type"]
        border_color = metadata["border_color"]

    if border_color is None and is_foil is not None:
        border_color = get_border_color_no_for_trading_cards(is_foil=is_foil)

    return {
        "appid": app_id,
        "item_type": item_type,
        "border_color": border_color,
    }


def query_goo_value(
    app_id: str,
    item_type: int | None,
    *,
    border_color: int | None = None,
    verbose: bool = True,
) -> int | None:
    metadata = validate_goo_value_metadata(
        {
            "app_id": app_id,
            "item_type": item_type,
            "border_color": border_color,
        },
    )
    if metadata is None:
        return None

    cookie = get_cookie_dict()
    req_data = get_steam_goo_value_parameters(
        app_id=metadata["app_id"],
        item_type=metadata["item_type"],
        border_color=metadata["border_color"],
        verbose=verbose,
    )
    resp_data = http_get(
        get_steam_goo_value_url(),
        params=req_data,
        cookie=cookie,
        timeout=TIMEOUT_IN_SECONDS,
    )
    cookie = update_cookie_from_response(cookie, resp_data)

    if not resp_data.ok:
        return None

    try:
        payload = resp_data.json()
    except (TypeError, ValueError):
        return None

    goo_value = parse_goo_value_response(payload)
    if verbose and goo_value is not None and goo_value > 0:
        print(
            f"AppID: {app_id} ; Item type: {item_type} ; "
            f"Border color: {border_color} ; Goo value: {goo_value} gems",
        )

    return goo_value


def get_listings_for_foil_cards(
    *,
    retrieve_listings_from_scratch: bool,
    listing_output_file_name: str | None = None,
    start_index: int = 0,
    verbose: bool = True,
) -> dict[str, dict]:
    if retrieve_listings_from_scratch:
        update_all_listings_for_foil_cards(start_index=start_index)

    if listing_output_file_name is None:
        listing_output_file_name = get_listing_output_file_name_for_foil_cards()

    all_listings = load_all_listings(listing_output_file_name)

    if verbose:
        print(f"#listings = {len(all_listings)}")

    return all_listings


def group_listing_hashes_by_app_id(
    all_listings: dict[str, dict],
    *,
    verbose: bool = True,
) -> dict[str, list[str]]:
    groups_by_app_id: dict[str, list[str]] = {}
    for listing_hash in all_listings:
        app_id = convert_listing_hash_to_app_id(listing_hash)

        try:
            groups_by_app_id[app_id].append(listing_hash)
        except KeyError:
            groups_by_app_id[app_id] = [listing_hash]

    if verbose:
        print(f"#app_ids = {len(groups_by_app_id)}")

    return groups_by_app_id


def find_cheapest_listing_hashes(
    all_listings: dict[str, dict],
    groups_by_app_id: dict[str, list[str]],
) -> list[str]:
    cheapest_listing_hashes = []

    for listing_hashes in groups_by_app_id.values():
        # Sort with respect to two attributes:
        #   - ascending sell prices,
        #   - **descending** volumes.
        #  So that, in case the sell price is equal for two listings, the listing with the highest volume is favored.

        sorted_listing_hashes = sorted(
            listing_hashes,
            key=lambda x: (
                all_listings[x]["sell_price"],
                -all_listings[x]["sell_listings"],
            ),
        )

        cheapest_listing_hash = sorted_listing_hashes[0]

        cheapest_listing_hashes.append(cheapest_listing_hash)

    return cheapest_listing_hashes


def find_representative_listing_hashes(
    groups_by_app_id: dict[str, list[str]],
    dictionary_of_representative_listing_hashes: dict[str, list[str]] | None = None,
) -> list[str]:
    representative_listing_hashes = []

    for app_id, listing_hashes in groups_by_app_id.items():
        if dictionary_of_representative_listing_hashes is not None:
            try:
                # For retro-compatibility, we try to use representative for which we previously downloaded item name ids
                previously_used_listing_hashes_for_app_id = (
                    dictionary_of_representative_listing_hashes[app_id]
                )
            except KeyError:
                previously_used_listing_hashes_for_app_id = None
        else:
            previously_used_listing_hashes_for_app_id = None

        # Sort with respect to lexicographical order.

        sorted_listing_hashes = sorted(listing_hashes)

        representative_listing_hash = sorted_listing_hashes[0]

        if (
            previously_used_listing_hashes_for_app_id is None
            or len(previously_used_listing_hashes_for_app_id) == 0
        ):
            # Append the first element found in groups_by_app_id, after sorting by lexicographical order:
            representative_listing_hashes.append(representative_listing_hash)
        else:
            # Concatenate the list of elements previously used, i.e. for which we should already have the item name ids.
            representative_listing_hashes += previously_used_listing_hashes_for_app_id

    return representative_listing_hashes


def find_eligible_listing_hashes(all_listings: dict[str, dict]) -> list[str]:
    # List eligible listing hashes (positive ask volume, and positive ask price)

    return [
        listing_hash
        for listing_hash in all_listings
        if all_listings[listing_hash]["sell_listings"] > 0
        and all_listings[listing_hash]["sell_price"] > 0
    ]


def filter_listings_with_arbitrary_price_threshold(
    all_listings: dict[str, dict],
    listing_hashes_to_filter_from: list[str],
    price_threshold_in_cents: Decimal | None = None,
    *,
    verbose: bool = True,
) -> list[str]:
    if price_threshold_in_cents is not None:
        filtered_cheapest_listing_hashes = []

        for listing_hash in listing_hashes_to_filter_from:
            ask = all_listings[listing_hash]["sell_price"]

            if ask < price_threshold_in_cents:
                filtered_cheapest_listing_hashes.append(listing_hash)

    else:
        filtered_cheapest_listing_hashes = listing_hashes_to_filter_from

    if verbose:
        print(f"#listings (after filtering) = {len(filtered_cheapest_listing_hashes)}")

    return filtered_cheapest_listing_hashes


def load_all_goo_details(
    goo_details_file_name: str | None = None,
    *,
    verbose: bool = True,
) -> dict[str, int | None]:
    if goo_details_file_name is None:
        goo_details_file_name = get_goo_details_file_name_for_foil_cards()

    try:
        loaded_goo_details = load_json(goo_details_file_name)
    except FileNotFoundError:
        loaded_goo_details = {}

    all_goo_details = loaded_goo_details if isinstance(loaded_goo_details, dict) else {}
    if verbose:
        print(f"Loading {len(all_goo_details)} goo details from disk.")

    return all_goo_details


def save_all_goo_details(
    all_goo_details: dict[str, int | None],
    goo_details_file_name: str | None = None,
) -> None:
    if goo_details_file_name is None:
        goo_details_file_name = get_goo_details_file_name_for_foil_cards()
    save_json(all_goo_details, goo_details_file_name)


def get_goo_cache_key_for_listing(
    listing_hash: str,
    all_listing_details: dict[str, ListingDetails] | None = None,
    listing_details_output_file_name: str | None = None,
) -> str | None:
    metadata = get_goo_value_metadata_for_listing(
        listing_hash,
        all_listing_details,
        listing_details_output_file_name,
    )
    return get_goo_cache_key(metadata) if metadata is not None else None


def _get_cached_goo_value(
    all_goo_details: dict[str, int | None],
    cache_key: str,
) -> int | None:
    value = all_goo_details.get(cache_key)
    return value if is_valid_goo_value(value) else None


def filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id(
    filtered_cheapest_listing_hashes: list[str],
    goo_details_file_name_for_for_foil_cards: str | None = None,
    *,
    all_listing_details: dict[str, ListingDetails] | None = None,
    verbose: bool = True,
) -> list[str]:
    if all_listing_details is None:
        return list(filtered_cheapest_listing_hashes)

    if goo_details_file_name_for_for_foil_cards is None:
        goo_details_file_name_for_for_foil_cards = (
            get_goo_details_file_name_for_foil_cards()
        )

    previously_downloaded_all_goo_details = load_all_goo_details(
        goo_details_file_name_for_for_foil_cards,
        verbose=verbose,
    )

    filtered_listing_hashes = []
    for listing_hash in filtered_cheapest_listing_hashes:
        cache_key = get_goo_cache_key_for_listing(
            listing_hash,
            all_listing_details,
        )
        if (
            cache_key is not None
            and _get_cached_goo_value(
                previously_downloaded_all_goo_details,
                cache_key,
            )
            is not None
        ):
            continue
        filtered_listing_hashes.append(listing_hash)

    return filtered_listing_hashes


def propagate_filter_to_representative_listing_hashes(
    listing_hashes_to_propagate_to: list[str],
    listing_hashes_to_propagate_from: list[str],
) -> list[str]:
    filtered_app_ids_based_on_price_threshold = [
        convert_listing_hash_to_app_id(listing_hash)
        for listing_hash in listing_hashes_to_propagate_from
    ]

    return [
        listing_hash
        for listing_hash in listing_hashes_to_propagate_to
        if convert_listing_hash_to_app_id(listing_hash)
        in filtered_app_ids_based_on_price_threshold
    ]


def try_again_to_download_item_type(
    app_ids_with_unreliable_goo_details: list[str],
    filtered_representative_listing_hashes: list[str],
    listing_details_output_file_name: str,
) -> None:
    listing_hashes_to_process = [
        listing_hash
        for listing_hash in filtered_representative_listing_hashes
        if convert_listing_hash_to_app_id(listing_hash)
        in app_ids_with_unreliable_goo_details
    ]

    update_all_listing_details(
        listing_hashes=listing_hashes_to_process,
        listing_details_output_file_name=listing_details_output_file_name,
    )


def try_again_to_download_goo_value(
    app_ids_with_unknown_goo_value: list[str],
    filtered_representative_listing_hashes: list[str],
    groups_by_app_id: dict[str, list[str]],
) -> None:
    filtered_representative_app_ids = [
        convert_listing_hash_to_app_id(listing_hash)
        for listing_hash in filtered_representative_listing_hashes
    ]
    app_ids_to_process = list(
        set(app_ids_with_unknown_goo_value).intersection(
            filtered_representative_app_ids,
        ),
    )

    download_missing_goo_details(
        groups_by_app_id=groups_by_app_id,
        listing_candidates=filtered_representative_listing_hashes,
        enforced_app_ids_to_process=app_ids_to_process,
    )


def get_minimal_ask_price_in_euros_on_steam_market() -> Decimal:
    return Decimal("0.03")  # in euros


def compute_unrewarding_threshold_in_gems(
    sack_of_gems_price_in_euros: Decimal | None = None,
    *,
    retrieve_gem_price_from_scratch: bool = False,
    verbose: bool = True,
) -> Decimal:
    # The minimal price of a card is 0.03€. A sack of 1000 gems can be bought from the Steam Market at the 'ask' price.
    #
    # Therefore, we can safely discard appIDs for which the cards are unrewarding, i.e. cards would be turned into fewer
    # gems than: get_minimal_ask_price_on_steam_market() * get_num_gems_per_sack_of_gems() / load_sack_of_gems_price().
    #
    # For instance, if a sack of 1000 gems costs 0.30€, then a card is unrewarding if it cannot be turned into more than
    # 0.03*1000/0.30 = 100 gems.

    if sack_of_gems_price_in_euros is None:
        # Load the price of a sack of 1000 gems
        sack_of_gems_price_in_euros = load_sack_of_gems_price(
            retrieve_gem_price_from_scratch=retrieve_gem_price_from_scratch,
            verbose=verbose,
        )

    num_gems_per_sack_of_gems = get_num_gems_per_sack_of_gems()

    minimal_ask = get_minimal_ask_price_in_euros_on_steam_market()

    return minimal_ask * num_gems_per_sack_of_gems / sack_of_gems_price_in_euros


def discard_necessarily_unrewarding_app_ids(
    all_goo_details: dict[str, int | None],
    app_ids_with_unreliable_goo_details: list[str] | None = None,
    app_ids_with_unknown_goo_value: list[str] | None = None,
    sack_of_gems_price_in_euros: Decimal | None = None,
    *,
    retrieve_gem_price_from_scratch: bool = False,
    verbose: bool = True,
) -> list[str]:
    if app_ids_with_unreliable_goo_details is None:
        app_ids_with_unreliable_goo_details = []
    if app_ids_with_unknown_goo_value is None:
        app_ids_with_unknown_goo_value = []

    app_ids_to_omit = set(
        app_ids_with_unreliable_goo_details + app_ids_with_unknown_goo_value,
    )
    unrewarding_threshold_in_gems = compute_unrewarding_threshold_in_gems(
        sack_of_gems_price_in_euros=sack_of_gems_price_in_euros,
        retrieve_gem_price_from_scratch=retrieve_gem_price_from_scratch,
        verbose=verbose,
    )

    potentially_rewarding_app_ids = set()
    for cache_key in all_goo_details:
        metadata = parse_goo_cache_key(cache_key)
        if metadata is None:
            continue
        app_id = metadata["app_id"]
        if app_id in app_ids_to_omit:
            continue
        goo_value = _get_cached_goo_value(all_goo_details, cache_key)
        if (
            goo_value is not None
            and Decimal(goo_value) >= unrewarding_threshold_in_gems
        ):
            potentially_rewarding_app_ids.add(app_id)

    sorted_app_ids = sorted(potentially_rewarding_app_ids, key=int)
    if verbose:
        print(
            f"There are {len(sorted_app_ids)} potentially rewarding appIDs.",
        )

    return sorted_app_ids


def safe_read_from_dict(
    input_dict: dict[str, int | None],
    input_key: int | str,
) -> int | None:
    input_key_as_str = str(input_key)

    try:
        value = input_dict[input_key_as_str]
    except KeyError:
        value = None

    return value


def find_listing_hashes_with_unknown_goo_value(
    listing_candidates: list[str],
    app_ids_with_unreliable_goo_details: list[str],
    all_goo_details: dict[str, int | None],
    *,
    all_listing_details: dict[str, ListingDetails] | None = None,
    verbose: bool = True,
) -> list[str]:
    if all_listing_details is None:
        all_listing_details = {}

    app_ids_with_unknown_goo_value = []

    for listing_hash in listing_candidates:
        app_id = convert_listing_hash_to_app_id(listing_hash)
        if app_id in app_ids_with_unreliable_goo_details:
            continue

        cache_key = get_goo_cache_key_for_listing(
            listing_hash,
            all_listing_details,
        )
        goo_value = (
            _get_cached_goo_value(all_goo_details, cache_key)
            if cache_key is not None
            else None
        )
        if goo_value is None and app_id not in app_ids_with_unknown_goo_value:
            app_ids_with_unknown_goo_value.append(app_id)

    if verbose:
        print(
            f"Unknown goo values for:\n{app_ids_with_unknown_goo_value}\nTotal: {len(app_ids_with_unknown_goo_value)} appIDs with unknown goo value.",
        )

    return app_ids_with_unknown_goo_value


def determine_whether_an_arbitrage_might_exist_for_foil_cards(
    eligible_listing_hashes: list[str],
    all_goo_details: dict[str, int | None],
    app_ids_with_unreliable_goo_details: list[str] | None = None,
    app_ids_with_unknown_goo_value: list[str] | None = None,
    all_listings: dict[str, dict] | None = None,
    listing_output_file_name: str | None = None,
    sack_of_gems_price_in_euros: Decimal | None = None,
    *,
    all_listing_details: dict[str, ListingDetails] | None = None,
    retrieve_gem_price_from_scratch: bool = True,
    verbose: bool = True,
) -> dict[str, dict[str, Decimal | int]]:
    if sack_of_gems_price_in_euros is None:
        sack_of_gems_price_in_euros = load_sack_of_gems_price(
            retrieve_gem_price_from_scratch=retrieve_gem_price_from_scratch,
            verbose=verbose,
        )

    if listing_output_file_name is None:
        listing_output_file_name = get_listing_output_file_name_for_foil_cards()
    if all_listings is None:
        all_listings = load_all_listings(
            listing_output_file_name=listing_output_file_name,
        )

    if all_listing_details is None:
        all_listing_details = {}
    if app_ids_with_unreliable_goo_details is None:
        app_ids_with_unreliable_goo_details = []
    if app_ids_with_unknown_goo_value is None:
        app_ids_with_unknown_goo_value = []

    num_gems_per_sack_of_gems = get_num_gems_per_sack_of_gems()
    sack_of_gems_price_in_cents = 100 * sack_of_gems_price_in_euros
    arbitrages = {}

    for listing_hash in eligible_listing_hashes:
        app_id = convert_listing_hash_to_app_id(listing_hash)
        if app_id in app_ids_with_unreliable_goo_details:
            if verbose:
                print(f"[X]\tUnreliable goo details for {listing_hash}")
            continue

        cache_key = get_goo_cache_key_for_listing(
            listing_hash,
            all_listing_details,
        )
        goo_value_in_gems = (
            _get_cached_goo_value(all_goo_details, cache_key)
            if cache_key is not None
            else None
        )
        if app_id in app_ids_with_unknown_goo_value or goo_value_in_gems is None:
            if verbose:
                print(f"[?]\tUnknown goo value for {listing_hash}")
            continue

        goo_value_in_cents = (
            Decimal(goo_value_in_gems)
            * sack_of_gems_price_in_cents
            / num_gems_per_sack_of_gems
        )
        current_listing = all_listings[listing_hash]
        ask_in_cents = current_listing["sell_price"]
        if ask_in_cents == 0:
            if verbose:
                print(
                    f"[!]\tImpossible ask price ({Decimal(ask_in_cents) / 100:.2f}{CURRENCY_SYMBOL}) for {listing_hash}",
                )
            continue

        profit_in_cents = goo_value_in_cents - ask_in_cents
        if profit_in_cents > 0:
            arbitrages[listing_hash] = {
                "profit": profit_in_cents / 100,
                "ask": Decimal(ask_in_cents) / 100,
                "goo_amount": goo_value_in_gems,
                "goo_value": goo_value_in_cents / 100,
            }

    return arbitrages


def print_arbitrages_for_foil_cards(
    arbitrages: dict[str, dict[str, Decimal | int]],
    *,
    use_numbered_bullet_points: bool = False,
) -> None:
    bullet_point = get_bullet_point_for_display(
        use_numbered_bullet_points=use_numbered_bullet_points,
    )

    sorted_arbitrages = sorted(
        arbitrages.keys(),
        key=lambda x: arbitrages[x]["profit"],
        reverse=True,
    )

    print("# Results for arbitrages with foil cards")

    for listing_hash in sorted_arbitrages:
        arbitrage = arbitrages[listing_hash]

        markdown_compatible_steam_market_url = get_steam_market_listing_url(
            listing_hash=listing_hash,
            render_as_json=False,
            replace_spaces=True,
            replace_parenthesis=True,
        )

        listing_hash_formatted_for_markdown = (
            f"[{listing_hash}]({markdown_compatible_steam_market_url})"
        )

        equivalent_price_for_sack_of_gems = (
            arbitrage["ask"] / arbitrage["goo_amount"] * get_num_gems_per_sack_of_gems()
        )

        print(
            f"{bullet_point}Profit: {arbitrage['profit']:.2f}{CURRENCY_SYMBOL}\t"
            f"{listing_hash_formatted_for_markdown}\t| buy for: "
            f"{arbitrage['ask']:.2f}{CURRENCY_SYMBOL} | turn into "
            f"{arbitrage['goo_amount']} gems ({arbitrage['goo_value']:.2f}{CURRENCY_SYMBOL}) | "
            f"~ {equivalent_price_for_sack_of_gems:.3f}{CURRENCY_SYMBOL} per gem sack",
        )


def find_app_ids_with_unknown_item_type_for_their_representatives(
    groups_by_app_id: dict[str, list[str]],
    listing_candidates: list[str],
    all_listing_details: dict[str, ListingDetails] | None = None,
    listing_details_output_file_name: str | None = None,
    *,
    verbose: bool = True,
) -> list[str]:
    all_listing_details = _load_listing_details(
        all_listing_details,
        listing_details_output_file_name,
    )
    app_ids_with_unreliable_goo_details = []

    for app_id, listing_hashes in groups_by_app_id.items():
        candidates = [
            listing_hash
            for listing_hash in listing_hashes
            if listing_hash in listing_candidates
        ]
        if not candidates:
            continue
        if any(
            get_goo_value_metadata_for_listing(
                listing_hash,
                all_listing_details,
            )
            is None
            for listing_hash in candidates
        ):
            app_ids_with_unreliable_goo_details.append(app_id)

    if verbose:
        print(
            f"Unknown item types for:\n{app_ids_with_unreliable_goo_details}\nTotal: {len(app_ids_with_unreliable_goo_details)} appIDs with unknown item type for their representative listing hashes.",
        )

    return app_ids_with_unreliable_goo_details


def download_missing_goo_details(
    groups_by_app_id: dict[str, list[str]],
    listing_candidates: list[str],
    all_listing_details: dict[str, ListingDetails] | None = None,
    listing_details_output_file_name: str | None = None,
    goo_details_file_name_for_for_foil_cards: str | None = None,
    enforced_app_ids_to_process: list[str] | None = None,
    num_queries_between_save: int = 100,
    *,
    verbose: bool = True,
) -> dict[str, int | None]:
    if goo_details_file_name_for_for_foil_cards is None:
        goo_details_file_name_for_for_foil_cards = (
            get_goo_details_file_name_for_foil_cards()
        )
    if enforced_app_ids_to_process is None:
        enforced_app_ids_to_process = []

    all_listing_details = _load_listing_details(
        all_listing_details,
        listing_details_output_file_name,
    )
    all_goo_details: dict[str, int | None] = load_all_goo_details(
        goo_details_file_name_for_for_foil_cards,
        verbose=verbose,
    )
    app_ids = set(groups_by_app_id)
    metadata_by_cache_key: dict[str, GooValueMetadata] = {}

    for listing_hash in listing_candidates:
        app_id = convert_listing_hash_to_app_id(listing_hash)
        if app_id not in app_ids:
            continue
        metadata = get_goo_value_metadata_for_listing(
            listing_hash,
            all_listing_details,
        )
        if metadata is None:
            continue

        cache_key = get_goo_cache_key(metadata)
        is_enforced = app_id in enforced_app_ids_to_process
        if (
            not is_enforced
            and _get_cached_goo_value(all_goo_details, cache_key) is not None
        ):
            continue
        metadata_by_cache_key[cache_key] = metadata

    cookie = get_cookie_dict()
    rate_limits = get_rate_limits(
        "market_listing",
        has_secured_cookie=bool(cookie),
    )

    def save_temporary_data() -> None:
        save_all_goo_details(
            all_goo_details,
            goo_details_file_name_for_for_foil_cards,
        )

    rate_limiter = RateLimiter(rate_limits, on_cooldown=save_temporary_data)
    query_count = 0

    for cache_key in sorted(
        metadata_by_cache_key,
        key=lambda key: tuple(int(part) for part in key.split(":")),
    ):
        metadata = metadata_by_cache_key[cache_key]
        rate_limiter.before_query()
        goo_value = query_goo_value(
            app_id=metadata["app_id"],
            item_type=metadata["item_type"],
            border_color=metadata["border_color"],
            verbose=verbose,
        )
        query_count += 1
        all_goo_details[cache_key] = goo_value

        if query_count % num_queries_between_save == 0:
            print(f"Saving after {query_count} queries.")
            save_all_goo_details(
                all_goo_details,
                goo_details_file_name_for_for_foil_cards,
            )

    if query_count > 0:
        print(f"Final save after {query_count} queries.")
        save_all_goo_details(
            all_goo_details,
            goo_details_file_name_for_for_foil_cards,
        )

    return all_goo_details


def find_representative_listing_hash_for_app_id(
    app_id: str,
    groups_by_app_id: dict[str, list[str]],
    listing_candidates: list[str] | None = None,
    dictionary_of_representative_listing_hashes: dict[str, list[str]] | None = None,
) -> str:
    if listing_candidates is None:
        listing_candidates = find_representative_listing_hashes(
            groups_by_app_id,
            dictionary_of_representative_listing_hashes,
        )

    if dictionary_of_representative_listing_hashes is not None:
        try:
            # For retro-compatibility, we try to use representative for which we previously downloaded item name ids
            previously_used_listing_hashes_for_app_id = (
                dictionary_of_representative_listing_hashes[app_id]
            )
        except KeyError:
            previously_used_listing_hashes_for_app_id = None
    else:
        previously_used_listing_hashes_for_app_id = None

    listing_hashes_for_app_id = groups_by_app_id[app_id]
    representative_listing_hash_for_app_id_as_a_set = set(
        listing_hashes_for_app_id,
    ).intersection(listing_candidates)

    if (
        previously_used_listing_hashes_for_app_id is not None
        and len(previously_used_listing_hashes_for_app_id) > 0
    ):
        representative_listing_hash_for_app_id_as_a_set = (
            representative_listing_hash_for_app_id_as_a_set.intersection(
                previously_used_listing_hashes_for_app_id,
            )
        )

    # Sort with respect to lexicographical order.
    sorted_representative_listing_hash_for_app_id_as_list = sorted(
        representative_listing_hash_for_app_id_as_a_set,
    )

    return (
        next(iter(sorted_representative_listing_hash_for_app_id_as_list))
        if sorted_representative_listing_hash_for_app_id_as_list
        else ""
    )


def _find_consistent_goo_value_metadata_for_app_id(
    app_id: str,
    groups_by_app_id: dict[str, list[str]],
    listing_candidates: list[str],
    all_listing_details: dict[str, ListingDetails] | None = None,
    listing_details_output_file_name: str | None = None,
) -> GooValueMetadata | None:
    all_listing_details = _load_listing_details(
        all_listing_details,
        listing_details_output_file_name,
    )
    metadata_by_cache_key: dict[str, GooValueMetadata] = {}

    for listing_hash in groups_by_app_id.get(app_id, []):
        if listing_hash not in listing_candidates:
            continue
        metadata = get_goo_value_metadata_for_listing(
            listing_hash,
            all_listing_details,
        )
        if metadata is None:
            return None
        metadata_by_cache_key[get_goo_cache_key(metadata)] = metadata

    if len(metadata_by_cache_key) != 1:
        return None

    return next(iter(metadata_by_cache_key.values()))


def find_item_type_for_app_id(
    app_id: str,
    groups_by_app_id: dict[str, list[str]],
    listing_candidates: list[str],
    all_listing_details: dict[str, ListingDetails] | None = None,
    listing_details_output_file_name: str | None = None,
    dictionary_of_representative_listing_hashes: dict[str, list[str]] | None = None,
    *,
    verbose: bool = False,
) -> int | None:
    del dictionary_of_representative_listing_hashes
    metadata = _find_consistent_goo_value_metadata_for_app_id(
        app_id,
        groups_by_app_id,
        listing_candidates,
        all_listing_details,
        listing_details_output_file_name,
    )
    if verbose and metadata is None:
        print(f"No unique validated goo metadata for appID {app_id}.")
    return metadata["item_type"] if metadata is not None else None


def download_goo_value_for_app_id(
    app_id: str,
    groups_by_app_id: dict[str, list[str]],
    listing_candidates: list[str],
    all_listing_details: dict[str, ListingDetails] | None = None,
    listing_details_output_file_name: str | None = None,
    dictionary_of_representative_listing_hashes: dict[str, list[str]] | None = None,
    *,
    verbose: bool = True,
) -> int | None:
    del dictionary_of_representative_listing_hashes
    metadata = _find_consistent_goo_value_metadata_for_app_id(
        app_id,
        groups_by_app_id,
        listing_candidates,
        all_listing_details,
        listing_details_output_file_name,
    )
    if metadata is None:
        return None

    return query_goo_value(
        app_id=metadata["app_id"],
        item_type=metadata["item_type"],
        border_color=metadata["border_color"],
        verbose=verbose,
    )


def build_dictionary_of_representative_listing_hashes(
    all_listing_details: dict[str, ListingDetails] | None = None,
    listing_details_output_file_name: str | None = None,
) -> dict[str, list[str]]:
    if listing_details_output_file_name is None:
        listing_details_output_file_name = (
            get_listing_details_output_file_name_for_foil_cards()
        )

    if all_listing_details is None:
        all_listing_details = load_all_listing_details(
            listing_details_output_file_name=listing_details_output_file_name,
        )

    dictionary_of_representative_listing_hashes: dict[str, list[str]] = {}

    for listing_hash in all_listing_details:
        app_id = convert_listing_hash_to_app_id(listing_hash)

        listing_details = all_listing_details[listing_hash]

        try:
            listing_details["item_type_no"]
        except KeyError:
            continue

        try:
            dictionary_of_representative_listing_hashes[app_id].append(listing_hash)
        except KeyError:
            dictionary_of_representative_listing_hashes[app_id] = [listing_hash]

    return dictionary_of_representative_listing_hashes
