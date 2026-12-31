import ast
import json
import math
import re
from decimal import Decimal
from typing import Any, TypeGuard
from urllib.parse import unquote

from bs4 import BeautifulSoup

from src.market_types import GooValueMetadata, ListingDetails
from src.utils import (
    convert_listing_hash_to_app_id,
    parse_ssr_query_data,
)

_GOO_VALUE_LINK_PATTERN = re.compile(
    r"javascript:GetGooValue\(\s*"
    r"(?P<context_id>[^,]+?)\s*,\s*"
    r"(?P<asset_id>[^,]+?)\s*,\s*"
    r"(?P<app_id>\d+)\s*,\s*"
    r"(?P<item_type>\d+)\s*,\s*"
    r"(?P<border_color>\d+)\s*\)\s*;?",
)

_IDENTITY_FIELD_MAP = {
    "appid": "app_id",
    "market_hash_name": "market_hash_name",
    "classid": "class_id",
    "instanceid": "instance_id",
    "contextid": "context_id",
    "assetid": "asset_id",
}
_IDENTITY_FIELDS = (
    "market_hash_name",
    "class_id",
    "instance_id",
    "context_id",
    "asset_id",
)
_PLACEHOLDERS = {
    "market_hash_name": {"%market_hash_name%"},
    "class_id": {"%classid%"},
    "instance_id": {"%instanceid%"},
    "context_id": {"%contextid%"},
    "asset_id": {"%assetid%"},
}


def _is_app_id(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and value.isdigit() and int(value) > 0


def _is_positive_int(value: Any) -> TypeGuard[int]:
    return type(value) is int and value > 0


def _is_border_color(value: Any) -> TypeGuard[int]:
    return type(value) is int and value in (0, 1)


def is_valid_goo_value(value: Any) -> TypeGuard[int]:
    return type(value) is int and value >= 0


def is_valid_fetched_at(value: Any) -> TypeGuard[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return False
    try:
        normalized = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(normalized) and value >= 0


_CACHE_TTL_ERROR = "cache_ttl_seconds must be finite and non-negative."


def validate_cache_ttl(cache_ttl_seconds: float | None) -> None:
    if cache_ttl_seconds is not None and (
        not math.isfinite(cache_ttl_seconds) or cache_ttl_seconds < 0
    ):
        raise ValueError(_CACHE_TTL_ERROR)


def is_cache_entry_fresh(
    fetched_at: Any,
    cache_ttl_seconds: float | None,
    now: float,
) -> bool:
    if cache_ttl_seconds is None:
        return True
    if not is_valid_fetched_at(fetched_at) or not math.isfinite(now):
        return False
    age = now - float(fetched_at)
    return 0 <= age < cache_ttl_seconds


def parse_goo_cache_entry(value: Any) -> tuple[int | None, float | None] | None:
    if value is None or is_valid_goo_value(value):
        return value, None
    if not isinstance(value, dict):
        return None

    raw_value = value.get("value")
    fetched_at = value.get("fetched_at")
    if not (raw_value is None or is_valid_goo_value(raw_value)):
        return None
    if not is_valid_fetched_at(fetched_at):
        return None
    return raw_value, float(fetched_at)


def make_goo_cache_payload(
    values: dict[str, int | None],
    fetched_at: dict[str, float],
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for cache_key, value in values.items():
        timestamp = fetched_at.get(cache_key)
        payload[cache_key] = (
            {"value": value, "fetched_at": timestamp}
            if timestamp is not None
            else value
        )
    return payload


def _identity_text(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
    elif isinstance(value, int):
        text = str(value)
    else:
        return None
    return text or None


def _is_placeholder(field: str, value: str) -> bool:
    return value in _PLACEHOLDERS.get(field, set())


def _is_valid_identity(field: str, value: str) -> bool:
    return _is_app_id(value) or _is_placeholder(field, value)


def _same_listing_hash(left: str, right: str) -> bool:
    return left == right or unquote(left) == unquote(right)


def validate_goo_value_metadata(value: Any) -> GooValueMetadata | None:
    if not isinstance(value, dict):
        return None

    app_id = value.get("app_id")
    item_type = value.get("item_type")
    border_color = value.get("border_color")
    if (
        not _is_app_id(app_id)
        or not _is_positive_int(item_type)
        or not _is_border_color(border_color)
    ):
        return None

    identity_values: dict[str, str] = {}
    for field in _IDENTITY_FIELDS:
        raw_value = value.get(field)
        if raw_value is None:
            continue
        normalized = _identity_text(raw_value)
        if normalized is None:
            return None
        identity_values[field] = normalized

    metadata: GooValueMetadata = {
        "app_id": app_id,
        "item_type": item_type,
        "border_color": border_color,
    }
    if "market_hash_name" in identity_values:
        metadata["market_hash_name"] = identity_values["market_hash_name"]
    if "class_id" in identity_values:
        metadata["class_id"] = identity_values["class_id"]
    if "instance_id" in identity_values:
        metadata["instance_id"] = identity_values["instance_id"]
    if "context_id" in identity_values:
        metadata["context_id"] = identity_values["context_id"]
    if "asset_id" in identity_values:
        metadata["asset_id"] = identity_values["asset_id"]
    return metadata


def parse_goo_value_action(
    goo_link: str,
    *,
    expected_app_id: str | None = None,
) -> GooValueMetadata | None:
    if not isinstance(goo_link, str):
        return None

    match = _GOO_VALUE_LINK_PATTERN.fullmatch(goo_link.strip())
    if match is None:
        return None

    context_id = match.group("context_id").strip().strip("'\"")
    asset_id = match.group("asset_id").strip().strip("'\"")
    if not _is_valid_identity("context_id", context_id) or not _is_valid_identity(
        "asset_id",
        asset_id,
    ):
        return None

    metadata = validate_goo_value_metadata(
        {
            "app_id": match.group("app_id"),
            "item_type": int(match.group("item_type")),
            "border_color": int(match.group("border_color")),
            "context_id": context_id,
            "asset_id": asset_id,
        },
    )
    if metadata is None:
        return None
    if expected_app_id is not None and metadata["app_id"] != str(expected_app_id):
        return None

    return metadata


def _metadata_identity(
    metadata: GooValueMetadata,
) -> tuple[
    str,
    int,
    int,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
]:
    return (
        metadata["app_id"],
        metadata["item_type"],
        metadata["border_color"],
        metadata.get("market_hash_name"),
        metadata.get("class_id"),
        metadata.get("instance_id"),
        metadata.get("context_id"),
        metadata.get("asset_id"),
    )


def _unique_metadata(
    candidates: list[GooValueMetadata],
) -> GooValueMetadata | None:
    if not candidates:
        return None

    first = candidates[0]
    identity = _metadata_identity(first)
    if any(_metadata_identity(candidate) != identity for candidate in candidates[1:]):
        return None

    return first


def _merge_identity(
    metadata: GooValueMetadata,
    identity: dict[str, str],
) -> GooValueMetadata | None:
    merged: dict[str, Any] = dict(metadata)
    for field, value in identity.items():
        existing = merged.get(field)
        if existing is not None and existing != value:
            placeholder = _is_placeholder(field, str(existing)) or _is_placeholder(
                field,
                value,
            )
            if not placeholder:
                return None
            if not _is_placeholder(field, str(existing)):
                continue
        merged[field] = value
    return validate_goo_value_metadata(merged)


def parse_goo_value_metadata_from_node(
    node: Any,
    *,
    expected_app_id: str | None = None,
    expected_listing_hash: str | None = None,
) -> GooValueMetadata | None:
    candidates: list[GooValueMetadata] = []
    invalid_action = False

    def walk(
        value: Any,
        identity: dict[str, str],
        asset_path: list[str] | None,
    ) -> None:
        nonlocal invalid_action

        if isinstance(value, list):
            for item in value:
                walk(item, identity, None)
            return
        if not isinstance(value, dict):
            return

        current_identity = dict(identity)
        captures_identity = "owner_actions" in value or asset_path is not None
        if captures_identity:
            for source_field, target_field in _IDENTITY_FIELD_MAP.items():
                if source_field not in value:
                    continue
                normalized = _identity_text(value[source_field])
                if normalized is None:
                    invalid_action = True
                    continue
                if target_field in {
                    "app_id",
                    "context_id",
                    "asset_id",
                } and not _is_valid_identity(
                    target_field,
                    normalized,
                ):
                    invalid_action = True
                    continue
                previous = current_identity.get(target_field)
                if previous is not None and previous != normalized:
                    invalid_action = True
                else:
                    current_identity[target_field] = normalized

        if asset_path is not None and "owner_actions" in value and len(asset_path) >= 3:
            path_identity = {
                "app_id": asset_path[-3],
                "context_id": asset_path[-2],
                "asset_id": asset_path[-1],
            }
            for field, path_value in path_identity.items():
                if not _is_valid_identity(field, path_value):
                    invalid_action = True
                    continue
                previous = current_identity.get(field)
                if previous is not None and previous != path_value:
                    invalid_action = True
                else:
                    current_identity[field] = path_value

        if "owner_actions" in value:
            owner_actions = value["owner_actions"]
            if not isinstance(owner_actions, list):
                invalid_action = True
            else:
                for action in owner_actions:
                    if not isinstance(action, dict):
                        invalid_action = True
                        continue
                    link = action.get("link")
                    if not isinstance(link, str) or "GetGooValue" not in link:
                        continue
                    metadata = parse_goo_value_action(
                        link,
                        expected_app_id=expected_app_id,
                    )
                    if metadata is None:
                        invalid_action = True
                        continue
                    merged = _merge_identity(metadata, current_identity)
                    if merged is None:
                        invalid_action = True
                        continue
                    market_hash_name = merged.get("market_hash_name")
                    if (
                        expected_listing_hash is not None
                        and market_hash_name is not None
                        and not _same_listing_hash(
                            market_hash_name,
                            expected_listing_hash,
                        )
                    ):
                        invalid_action = True
                        continue
                    candidates.append(merged)

        for key, child in value.items():
            if key == "owner_actions":
                continue
            if key == "assets" and isinstance(child, dict):
                walk(child, current_identity, [])
            elif (
                asset_path is not None
                and len(asset_path) < 3
                and isinstance(child, dict)
            ):
                walk(child, current_identity, [*asset_path, str(key)])
            else:
                walk(child, current_identity, None)

    walk(node, {}, None)
    if invalid_action:
        return None

    return _unique_metadata(candidates)


def parse_goo_value_metadata_from_script(
    script: str,
    *,
    expected_app_id: str | None = None,
    expected_listing_hash: str | None = None,
) -> GooValueMetadata | None:
    start_marker = "var g_rgAssets ="
    end_marker = "var g_rgListingInfo ="
    start = script.find(start_marker)
    if start < 0:
        return None
    end = script.find(end_marker, start + len(start_marker))
    if end < 0:
        return None

    raw_assets = script[start + len(start_marker) : end].strip().rstrip(";")
    try:
        assets = json.loads(raw_assets)
    except (json.JSONDecodeError, TypeError):
        try:
            assets = ast.literal_eval(raw_assets)
        except (SyntaxError, ValueError, TypeError):
            return None

    return parse_goo_value_metadata_from_node(
        assets,
        expected_app_id=expected_app_id,
        expected_listing_hash=expected_listing_hash,
    )


def parse_goo_value_metadata_from_ssr(
    html_doc: str,
    *,
    expected_app_id: str | None = None,
    expected_listing_hash: str | None = None,
) -> GooValueMetadata | None:
    query_data = parse_ssr_query_data(html_doc)
    if query_data is None:
        return None

    return parse_goo_value_metadata_from_node(
        query_data,
        expected_app_id=expected_app_id,
        expected_listing_hash=expected_listing_hash,
    )


def parse_goo_value_metadata_from_html(
    html_doc: str,
    *,
    expected_app_id: str | None = None,
    expected_listing_hash: str | None = None,
) -> GooValueMetadata | None:
    soup = BeautifulSoup(html_doc, "html.parser")
    candidates: list[GooValueMetadata] = []
    legacy_present = False
    legacy_invalid = False

    for script in soup.find_all("script"):
        script_text = str(script)
        if "var g_rgAssets" not in script_text:
            continue
        legacy_present = True
        metadata = parse_goo_value_metadata_from_script(
            script_text,
            expected_app_id=expected_app_id,
            expected_listing_hash=expected_listing_hash,
        )
        if metadata is None:
            legacy_invalid = True
        else:
            candidates.append(metadata)

    if legacy_invalid:
        return None

    query_data = parse_ssr_query_data(html_doc)
    if query_data is not None:
        metadata = parse_goo_value_metadata_from_node(
            query_data,
            expected_app_id=expected_app_id,
            expected_listing_hash=expected_listing_hash,
        )
        if metadata is None:
            return None
        candidates.append(metadata)
    elif not legacy_present:
        return None

    return _unique_metadata(candidates)


def get_goo_value_metadata_from_listing_details(
    listing_hash: str,
    listing_details: ListingDetails | None,
) -> GooValueMetadata | None:
    if listing_details is None:
        return None

    expected_app_id = convert_listing_hash_to_app_id(listing_hash)
    raw_metadata: dict[str, Any] = {
        "app_id": listing_details.get("goo_app_id"),
        "item_type": listing_details.get("item_type_no"),
        "border_color": listing_details.get("border_color_no"),
    }
    for field in _IDENTITY_FIELDS:
        value = listing_details.get(field)
        if value is not None:
            raw_metadata[field] = value

    metadata = validate_goo_value_metadata(raw_metadata)
    if metadata is None or metadata["app_id"] != expected_app_id:
        return None

    market_hash_name = metadata.get("market_hash_name")
    if market_hash_name is not None and not _same_listing_hash(
        market_hash_name,
        listing_hash,
    ):
        return None

    class_id = metadata.get("class_id")
    instance_id = metadata.get("instance_id")
    if (class_id is None) != (instance_id is None):
        return None
    context_id = metadata.get("context_id")
    asset_id = metadata.get("asset_id")
    if (context_id is None) != (asset_id is None):
        return None

    for field in _IDENTITY_FIELDS:
        value = metadata.get(field)
        if not isinstance(value, str):
            continue
        if _is_placeholder(field, value):
            return None
        if field in {"context_id", "asset_id"} and not _is_app_id(value):
            return None

    return metadata


def get_goo_cache_key(metadata: GooValueMetadata) -> str:
    return f"{metadata['app_id']}:{metadata['item_type']}:{metadata['border_color']}"


def parse_goo_cache_key(cache_key: str) -> GooValueMetadata | None:
    parts = cache_key.split(":")
    if len(parts) != 3:
        return None

    try:
        item_type = int(parts[1])
        border_color = int(parts[2])
    except ValueError:
        return None

    return validate_goo_value_metadata(
        {
            "app_id": parts[0],
            "item_type": item_type,
            "border_color": border_color,
        },
    )


def parse_goo_value_response(payload: Any) -> int | None:
    if not isinstance(payload, dict):
        return None

    success = payload.get("success")
    if not ((type(success) is int and success == 1) or success is True):
        return None

    raw_value = payload.get("goo_value")
    if type(raw_value) is int:
        value = raw_value
    elif isinstance(raw_value, str) and raw_value.strip().isdigit():
        value = int(raw_value.strip())
    else:
        return None

    return value if is_valid_goo_value(value) else None
