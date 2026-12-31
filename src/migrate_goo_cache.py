import argparse
from pathlib import Path
from typing import Any

from src.goo_utils import (
    get_goo_cache_key,
    get_goo_value_metadata_from_listing_details,
    is_valid_goo_value,
    parse_goo_cache_key,
)
from src.json_utils import load_json, save_json
from src.market_types import ListingDetails
from src.utils import convert_listing_hash_to_app_id

_SOURCE_DESTINATION_ERROR = "Source and destination cache paths must be different."
_SOURCE_TYPE_ERROR = "The source goo cache must contain a JSON object."
_LISTING_DETAILS_TYPE_ERROR = "Listing details must contain a JSON object."


def _legacy_cache_key_for_app_id(
    app_id: str,
    all_listing_details: dict[str, ListingDetails],
) -> str | None:
    candidate_keys: set[str] = set()
    for listing_hash, listing_details in all_listing_details.items():
        if convert_listing_hash_to_app_id(listing_hash) != app_id:
            continue
        metadata = get_goo_value_metadata_from_listing_details(
            listing_hash,
            listing_details,
        )
        if metadata is not None:
            candidate_keys.add(get_goo_cache_key(metadata))

    if len(candidate_keys) != 1:
        return None
    return next(iter(candidate_keys))


def migrate_legacy_goo_cache(
    source_file_name: str,
    destination_file_name: str,
    all_listing_details: dict[str, ListingDetails],
) -> dict[str, int | None]:
    if Path(source_file_name).resolve() == Path(destination_file_name).resolve():
        raise ValueError(_SOURCE_DESTINATION_ERROR)

    loaded_source: Any = load_json(source_file_name)
    if not isinstance(loaded_source, dict):
        raise TypeError(_SOURCE_TYPE_ERROR)

    migrated: dict[str, int | None] = {}
    for cache_key, value in loaded_source.items():
        if not isinstance(cache_key, str):
            continue
        if parse_goo_cache_key(cache_key) is not None:
            if value is None or is_valid_goo_value(value):
                migrated[cache_key] = value
            continue
        if not cache_key.isdigit() or int(cache_key) <= 0:
            continue
        if not is_valid_goo_value(value):
            continue

        destination_key = _legacy_cache_key_for_app_id(
            cache_key,
            all_listing_details,
        )
        if destination_key is not None:
            migrated[destination_key] = value

    save_json(migrated, destination_file_name)
    return migrated


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Copy a goo cache to a new file, migrating only unambiguous legacy app-only entries.",
    )
    parser.add_argument("--source", required=True, help="existing cache to read")
    parser.add_argument(
        "--destination",
        required=True,
        help="new cache to write; must differ from the source",
    )
    parser.add_argument(
        "--listing-details",
        required=True,
        help="validated listing-details JSON used to resolve legacy app IDs",
    )
    return parser


def main(argv: list[str] | None = None) -> bool:
    args = build_argument_parser().parse_args(argv)
    loaded_listing_details: Any = load_json(args.listing_details)
    if not isinstance(loaded_listing_details, dict):
        raise TypeError(_LISTING_DETAILS_TYPE_ERROR)

    migrated = migrate_legacy_goo_cache(
        args.source,
        args.destination,
        loaded_listing_details,
    )
    print(f"Wrote {len(migrated)} validated cache entries to {args.destination}.")
    return True


if __name__ == "__main__":
    main()
