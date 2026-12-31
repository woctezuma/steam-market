import argparse
from pathlib import Path
from typing import Any

from src.goo_utils import (
    get_goo_cache_key,
    get_goo_value_metadata_from_listing_details,
    make_goo_cache_payload,
    parse_goo_cache_entry,
    parse_goo_cache_key,
)
from src.json_utils import load_json, save_json
from src.market_types import ListingDetails
from src.utils import convert_listing_hash_to_app_id

_SOURCE_DESTINATION_ERROR = "Source and destination cache paths must be different."
_SOURCE_TYPE_ERROR = "The source goo cache must contain a JSON object."
_LISTING_DETAILS_TYPE_ERROR = "Listing details must contain a JSON object."
_DESTINATION_EXISTS_ERROR = (
    "Destination cache already exists; explicit overwrite is required."
)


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
    *,
    overwrite: bool = False,
    conflicts: list[str] | None = None,
    skipped: list[str] | None = None,
) -> dict[str, int | None]:
    source_path = Path(source_file_name)
    destination_path = Path(destination_file_name)
    if source_path.resolve() == destination_path.resolve():
        raise ValueError(_SOURCE_DESTINATION_ERROR)
    if destination_path.exists() and not overwrite:
        raise FileExistsError(_DESTINATION_EXISTS_ERROR)

    loaded_source: Any = load_json(source_file_name)
    if not isinstance(loaded_source, dict):
        raise TypeError(_SOURCE_TYPE_ERROR)

    explicit_entries: dict[str, tuple[int | None, float | None]] = {}
    explicit_keys: set[str] = set()
    legacy_entries: list[tuple[str, int]] = []
    for cache_key, raw_value in loaded_source.items():
        if not isinstance(cache_key, str):
            if skipped is not None:
                skipped.append("non-string cache key")
            continue

        parsed = parse_goo_cache_entry(raw_value)
        if parse_goo_cache_key(cache_key) is not None:
            explicit_keys.add(cache_key)
            if parsed is None:
                if skipped is not None:
                    skipped.append(f"{cache_key}: invalid composite entry")
                continue
            explicit_entries[cache_key] = parsed
            continue

        if not cache_key.isdigit() or int(cache_key) <= 0:
            if skipped is not None:
                skipped.append(f"{cache_key}: invalid legacy app ID")
            continue
        if parsed is None or parsed[0] is None:
            if skipped is not None:
                skipped.append(f"{cache_key}: invalid or unknown legacy value")
            continue
        legacy_entries.append((cache_key, parsed[0]))

    migrated: dict[str, int | None] = {
        cache_key: value for cache_key, (value, _) in explicit_entries.items()
    }
    migrated_fetched_at = {
        cache_key: timestamp
        for cache_key, (_, timestamp) in explicit_entries.items()
        if timestamp is not None
    }
    legacy_candidates: dict[str, list[tuple[str, int]]] = {}
    for cache_key, value in legacy_entries:
        destination_key = _legacy_cache_key_for_app_id(
            cache_key,
            all_listing_details,
        )
        if destination_key is None:
            if skipped is not None:
                skipped.append(f"{cache_key}: ambiguous or invalid listing metadata")
            continue
        legacy_candidates.setdefault(destination_key, []).append((cache_key, value))

    for destination_key, candidates in legacy_candidates.items():
        values = {value for _, value in candidates}
        if destination_key in explicit_keys:
            explicit_value = migrated.get(destination_key)
            if conflicts is not None and any(
                value != explicit_value for value in values
            ):
                conflicts.append(
                    f"{destination_key}: kept explicit composite entry over legacy candidates",
                )
            continue
        if len(values) != 1:
            if conflicts is not None:
                sources = ", ".join(source for source, _ in candidates)
                conflicts.append(
                    f"{destination_key}: conflicting legacy entries ({sources})"
                )
            continue

        value = candidates[0][1]
        migrated[destination_key] = value
        if len(candidates) > 1 and skipped is not None:
            skipped.append(f"{destination_key}: duplicate equivalent legacy entries")

    try:
        save_json(
            make_goo_cache_payload(migrated, migrated_fetched_at),
            destination_file_name,
            overwrite=overwrite,
        )
    except FileExistsError:
        if overwrite:
            raise
        raise FileExistsError(_DESTINATION_EXISTS_ERROR) from None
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
    parser.add_argument(
        "--overwrite",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="allow replacing an existing destination cache",
    )
    return parser


def main(argv: list[str] | None = None) -> bool:
    args = build_argument_parser().parse_args(argv)
    loaded_listing_details: Any = load_json(args.listing_details)
    if not isinstance(loaded_listing_details, dict):
        raise TypeError(_LISTING_DETAILS_TYPE_ERROR)

    conflicts: list[str] = []
    skipped: list[str] = []
    migrated = migrate_legacy_goo_cache(
        args.source,
        args.destination,
        loaded_listing_details,
        overwrite=args.overwrite,
        conflicts=conflicts,
        skipped=skipped,
    )
    for message in conflicts:
        print(f"Conflict: {message}")
    for message in skipped:
        print(f"Skipped: {message}")
    print(
        f"Wrote {len(migrated)} validated cache entries to {args.destination}; "
        f"{len(conflicts)} conflicts and {len(skipped)} skipped entries.",
    )
    return True


if __name__ == "__main__":
    main()
