# Objective: find market arbitrages with foil cards, e.g. buy a foil card and turn it into more gems than its cost.
#
# Caveat: the goal is not to make a profit by selling the gems afterwards! The goal is to acquire gems, this is why
# ALL the computations are performed with fee included: opportunities are compared from the perspective of the buyer.
#
# In summary, we do not care about buy orders here! We only care about sell orders!
import argparse
from collections.abc import Callable
from decimal import Decimal
from typing import Final

from src.goo_utils import validate_cache_ttl
from src.market_foil_utils import (
    create_shared_rate_limiter,
    determine_whether_an_arbitrage_might_exist_for_foil_cards,
    discard_necessarily_unrewarding_app_ids,
    download_missing_goo_details,
    filter_listings_with_arbitrary_price_threshold,
    filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id,
    find_eligible_listing_hashes,
    find_listing_hashes_with_unknown_goo_value,
    find_listing_hashes_with_unknown_item_type,
    get_listings_for_foil_cards,
    group_listing_hashes_by_app_id,
    print_arbitrages_for_foil_cards,
)
from src.market_listing import get_item_nameid_batch, load_all_listing_details
from src.rate_limit_utils import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_RETRY_BACKOFF_SECONDS,
    MAX_RETRY_COUNT,
    RateLimiter,
    validate_retry_options,
)
from src.sack_of_gems import load_sack_of_gems_price
from src.utils import (
    get_goo_details_file_name_for_foil_cards,
    get_listing_details_output_file_name_for_foil_cards,
    get_listing_output_file_name_for_foil_cards,
)

DEFAULT_RETRIEVE_LISTINGS_FROM_SCRATCH: Final[bool] = True
DEFAULT_RETRIEVE_GEM_PRICE_FROM_SCRATCH: Final[bool] = True
DEFAULT_REFRESH_GOO_DATA: Final[bool] = False
DEFAULT_GOO_DATA_TTL_SECONDS: Final[float] = 86400.0
DEFAULT_VERBOSE: Final[bool] = True


def apply_workflow_for_foil_cards(
    *,
    retrieve_listings_from_scratch: bool = DEFAULT_RETRIEVE_LISTINGS_FROM_SCRATCH,
    price_threshold_in_cents_for_a_foil_card: Decimal | None = None,
    retrieve_gem_price_from_scratch: bool = DEFAULT_RETRIEVE_GEM_PRICE_FROM_SCRATCH,
    enforced_sack_of_gems_price: Decimal | None = None,  # price in euros
    start_index: int = 0,
    refresh_goo_data: bool = DEFAULT_REFRESH_GOO_DATA,
    goo_data_ttl_seconds: float | None = DEFAULT_GOO_DATA_TTL_SECONDS,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
    rate_limiter: RateLimiter | None = None,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
    verbose: bool = DEFAULT_VERBOSE,
) -> bool:
    validate_cache_ttl(goo_data_ttl_seconds)
    validate_retry_options(max_retries, retry_backoff_seconds)
    limiter = rate_limiter if rate_limiter is not None else create_shared_rate_limiter()
    failed_metadata_listing_hashes: set[str] = set()
    failed_goo_cache_keys: set[str] = set()
    listing_output_file_name = get_listing_output_file_name_for_foil_cards()
    listing_details_output_file_name = (
        get_listing_details_output_file_name_for_foil_cards()
    )
    goo_details_file_name_for_for_foil_cards = (
        get_goo_details_file_name_for_foil_cards()
    )

    # Fetch all the listings of foil cards

    all_listings = get_listings_for_foil_cards(
        retrieve_listings_from_scratch=retrieve_listings_from_scratch,
        listing_output_file_name=listing_output_file_name,
        start_index=start_index,
        verbose=verbose,
    )

    # Group listings by appID

    groups_by_app_id = group_listing_hashes_by_app_id(
        all_listings,
        verbose=verbose,
    )

    # List eligible listing hashes (positive ask volume, and positive ask price)

    eligible_listing_hashes = find_eligible_listing_hashes(all_listings)
    eligible_listing_hashes = filter_listings_with_arbitrary_price_threshold(
        all_listings=all_listings,
        listing_hashes_to_filter_from=eligible_listing_hashes,
        price_threshold_in_cents=price_threshold_in_cents_for_a_foil_card,
        verbose=verbose,
    )

    get_item_nameid_batch(
        eligible_listing_hashes,
        listing_details_output_file_name=listing_details_output_file_name,
        require_goo_metadata=True,
        force_goo_metadata_refresh=refresh_goo_data,
        cache_ttl_seconds=goo_data_ttl_seconds,
        rate_limiter=limiter,
        max_retries=max_retries,
        retry_backoff_seconds=retry_backoff_seconds,
        clock=clock,
        sleep=sleep,
        refresh_failures=failed_metadata_listing_hashes,
    )

    if enforced_sack_of_gems_price is None:
        sack_of_gems_price_in_euros = load_sack_of_gems_price(
            retrieve_gem_price_from_scratch=retrieve_gem_price_from_scratch,
            verbose=verbose,
        )
    else:
        sack_of_gems_price_in_euros = enforced_sack_of_gems_price

    try:
        all_listing_details = load_all_listing_details(
            listing_details_output_file_name=listing_details_output_file_name,
        )
    except FileNotFoundError:
        all_listing_details = {}
    goo_listing_candidates = [
        listing_hash
        for listing_hash in eligible_listing_hashes
        if listing_hash not in failed_metadata_listing_hashes
    ]
    filtered_goo_listing_hashes = filter_out_listing_hashes_if_goo_details_are_already_known_for_app_id(
        goo_listing_candidates,
        goo_details_file_name_for_for_foil_cards=goo_details_file_name_for_for_foil_cards,
        all_listing_details=all_listing_details,
        force_refresh=refresh_goo_data,
        cache_ttl_seconds=goo_data_ttl_seconds,
        clock=clock,
        verbose=verbose,
    )
    all_goo_details = download_missing_goo_details(
        groups_by_app_id=groups_by_app_id,
        listing_candidates=filtered_goo_listing_hashes,
        all_listing_details=all_listing_details,
        listing_details_output_file_name=listing_details_output_file_name,
        goo_details_file_name_for_for_foil_cards=goo_details_file_name_for_for_foil_cards,
        force_refresh=refresh_goo_data,
        cache_ttl_seconds=goo_data_ttl_seconds,
        rate_limiter=limiter,
        max_retries=max_retries,
        retry_backoff_seconds=retry_backoff_seconds,
        clock=clock,
        sleep=sleep,
        refresh_failures=failed_goo_cache_keys,
        verbose=verbose,
    )

    listing_hashes_with_unreliable_goo_details = (
        find_listing_hashes_with_unknown_item_type(
            listing_candidates=eligible_listing_hashes,
            all_listing_details=all_listing_details,
            listing_details_output_file_name=listing_details_output_file_name,
            verbose=verbose,
        )
    )
    listing_hashes_with_unreliable_goo_details = list(
        dict.fromkeys(
            [
                *listing_hashes_with_unreliable_goo_details,
                *failed_metadata_listing_hashes,
            ],
        ),
    )
    listing_hashes_with_unknown_goo_value = find_listing_hashes_with_unknown_goo_value(
        listing_candidates=eligible_listing_hashes,
        listing_hashes_with_unreliable_goo_details=listing_hashes_with_unreliable_goo_details,
        all_goo_details=all_goo_details,
        all_listing_details=all_listing_details,
        unusable_goo_cache_keys=failed_goo_cache_keys,
        verbose=verbose,
    )

    # Solely for information purpose, count the number of potentially rewarding appIDs.
    #
    # NB: this information is not used, but one could imagine only retrieving the ask price of potentially rewarding
    #     appIDs, so that time is not lost retrieving the ask price of necessarily unrewarding appIDs.
    #     Indeed, this could halve the number of queries, e.g. as of January 2020, there are:
    #     - 8872 appIDs in total,
    #     - out of which 4213 to 4257 are potentially rewarding appIDs, so 47% - 48% of the appIDs.

    discard_necessarily_unrewarding_app_ids(
        all_goo_details=all_goo_details,
        listing_hashes_with_unreliable_goo_details=listing_hashes_with_unreliable_goo_details,
        listing_hashes_with_unknown_goo_value=listing_hashes_with_unknown_goo_value,
        sack_of_gems_price_in_euros=sack_of_gems_price_in_euros,
        retrieve_gem_price_from_scratch=retrieve_gem_price_from_scratch,
        verbose=verbose,
    )

    # Find market arbitrages

    arbitrages = determine_whether_an_arbitrage_might_exist_for_foil_cards(
        eligible_listing_hashes,
        all_goo_details=all_goo_details,
        listing_hashes_with_unreliable_goo_details=listing_hashes_with_unreliable_goo_details,
        listing_hashes_with_unknown_goo_value=listing_hashes_with_unknown_goo_value,
        all_listings=all_listings,
        listing_output_file_name=listing_output_file_name,
        sack_of_gems_price_in_euros=sack_of_gems_price_in_euros,
        all_listing_details=all_listing_details,
        unusable_goo_cache_keys=failed_goo_cache_keys,
        retrieve_gem_price_from_scratch=retrieve_gem_price_from_scratch,
        verbose=verbose,
    )

    print_arbitrages_for_foil_cards(
        arbitrages,
        use_numbered_bullet_points=True,
    )

    return True


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Find market arbitrages with foil cards, e.g. buy a foil card and turn it into more gems than its cost.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    parser.add_argument(
        "--retrieve-listings-from-scratch",
        action=argparse.BooleanOptionalAction,
        default=DEFAULT_RETRIEVE_LISTINGS_FROM_SCRATCH,
    )
    parser.add_argument(
        "--price-threshold-in-cents-for-a-foil-card",
        type=Decimal,
        default=None,
        help="maximum foil-card ask price in cents",
    )
    parser.add_argument(
        "--retrieve-gem-price-from-scratch",
        action=argparse.BooleanOptionalAction,
        default=DEFAULT_RETRIEVE_GEM_PRICE_FROM_SCRATCH,
    )
    parser.add_argument(
        "--enforced-sack-of-gems-price",
        type=Decimal,
        default=None,
        help="price in euros",
    )
    parser.add_argument(
        "--start-index",
        type=int,
        default=0,
        help="to resume the update in case of wrong status code",
    )
    parser.add_argument(
        "--refresh-goo-data",
        action=argparse.BooleanOptionalAction,
        default=DEFAULT_REFRESH_GOO_DATA,
        help="refresh valid listing metadata and cached goo values",
    )
    parser.add_argument(
        "--goo-data-ttl-seconds",
        type=float,
        default=DEFAULT_GOO_DATA_TTL_SECONDS,
        help="maximum age of cached listing metadata and goo values; 0 forces expiry",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=DEFAULT_MAX_RETRIES,
        help=f"maximum retries (0-{MAX_RETRY_COUNT}) for transient listing and goo failures",
    )
    parser.add_argument(
        "--retry-backoff-seconds",
        type=float,
        default=DEFAULT_RETRY_BACKOFF_SECONDS,
        help="initial exponential backoff between transient retries",
    )
    parser.add_argument(
        "--verbose",
        action=argparse.BooleanOptionalAction,
        default=DEFAULT_VERBOSE,
    )

    return parser


def main(argv: list[str] | None = None) -> bool:
    args = build_argument_parser().parse_args(argv)

    apply_workflow_for_foil_cards(**vars(args))

    return True


if __name__ == "__main__":
    main()
