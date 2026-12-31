import ast
import json
import re
from typing import Any, TypeGuard

from bs4 import BeautifulSoup

from src.market_types import GooValueMetadata, ListingDetails
from src.utils import (
    convert_listing_hash_to_app_id,
    iter_json_values,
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


def _is_app_id(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and value.isdigit() and int(value) > 0


def _is_positive_int(value: Any) -> TypeGuard[int]:
    return type(value) is int and value > 0


def _is_border_color(value: Any) -> TypeGuard[int]:
    return type(value) is int and value in (0, 1)


def is_valid_goo_value(value: Any) -> TypeGuard[int]:
    return type(value) is int and value >= 0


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

    return {
        "app_id": app_id,
        "item_type": item_type,
        "border_color": border_color,
    }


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
    if not context_id or not asset_id:
        return None

    metadata = validate_goo_value_metadata(
        {
            "app_id": match.group("app_id"),
            "item_type": int(match.group("item_type")),
            "border_color": int(match.group("border_color")),
        },
    )
    if metadata is None:
        return None
    if expected_app_id is not None and metadata["app_id"] != str(expected_app_id):
        return None

    return metadata


def _metadata_identity(metadata: GooValueMetadata) -> tuple[str, int, int]:
    return (
        metadata["app_id"],
        metadata["item_type"],
        metadata["border_color"],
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


def parse_goo_value_metadata_from_node(
    node: Any,
    *,
    expected_app_id: str | None = None,
) -> GooValueMetadata | None:
    candidates: list[GooValueMetadata] = []
    invalid_action = False

    for value in iter_json_values(node):
        if not isinstance(value, dict):
            continue
        owner_actions = value.get("owner_actions")
        if not isinstance(owner_actions, list):
            continue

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
            else:
                candidates.append(metadata)

    if invalid_action:
        return None

    return _unique_metadata(candidates)


def parse_goo_value_metadata_from_script(
    script: str,
    *,
    expected_app_id: str | None = None,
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
    )


def parse_goo_value_metadata_from_ssr(
    html_doc: str,
    *,
    expected_app_id: str | None = None,
) -> GooValueMetadata | None:
    query_data = parse_ssr_query_data(html_doc)
    if query_data is None:
        return None

    return parse_goo_value_metadata_from_node(
        query_data,
        expected_app_id=expected_app_id,
    )


def parse_goo_value_metadata_from_html(
    html_doc: str,
    *,
    expected_app_id: str | None = None,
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
    metadata = validate_goo_value_metadata(
        {
            "app_id": listing_details.get("goo_app_id"),
            "item_type": listing_details.get("item_type_no"),
            "border_color": listing_details.get("border_color_no"),
        },
    )
    if metadata is None or metadata["app_id"] != expected_app_id:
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
