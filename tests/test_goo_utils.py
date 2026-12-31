import json
from typing import Any

import pytest

from src import goo_utils
from tests.helpers import MOCK_LISTING_HTML, MOCK_LISTING_HTML_SSR


def make_action(
    item_type: int = 3, app_id: int = 753, border_color: int = 1
) -> dict[str, str]:
    return {
        "name": "Turn into Gems...",
        "link": f"javascript:GetGooValue( '6', '123', {app_id}, {item_type}, {border_color} )",
    }


def test_parse_goo_value_action_extracts_validated_tuple() -> None:
    link = "javascript:GetGooValue( '%contextid%', '%assetid%', 1017900, 3, 1 )"

    assert goo_utils.parse_goo_value_action(link) == {
        "app_id": "1017900",
        "item_type": 3,
        "border_color": 1,
        "context_id": "%contextid%",
        "asset_id": "%assetid%",
    }
    assert goo_utils.parse_goo_value_action(link, expected_app_id="1017900") is not None
    assert goo_utils.parse_goo_value_action(link, expected_app_id="753") is None


def test_parse_goo_value_action_rejects_malformed_links() -> None:
    links = [
        "javascript:foo( '6', '123', 753, 3, 1 )",
        "javascript:GetGooValue( '6', '123', 753, 3 )",
        "javascript:GetGooValue( '6', '123', 0, 3, 1 )",
        "javascript:GetGooValue( '6', '123', 753, 0, 1 )",
        "javascript:GetGooValue( '6', '123', 753, 3, 2 )",
        "javascript:GetGooValue( '6', '123', 753, xyz, 1 )",
        "javascript:GetGooValue( 'not-a-context', '123', 753, 3, 1 )",
        "javascript:GetGooValue( '6', 'not-an-asset', 753, 3, 1 )",
        "prefix javascript:GetGooValue( '6', '123', 753, 3, 1 )",
        "javascript:GetGooValue( '6', '123', 753, 3, 1 ) trailing",
    ]

    for link in links:
        assert goo_utils.parse_goo_value_action(link) is None


def test_parse_metadata_from_node_rejects_conflicts_and_malformed_actions() -> None:
    node = {
        "assets": {
            "753": {
                "6": {
                    "123": {"owner_actions": [make_action(item_type=3)]},
                    "124": {"owner_actions": [make_action(item_type=4)]},
                },
            },
        },
    }

    assert goo_utils.parse_goo_value_metadata_from_node(node) is None

    matching_action = make_action(item_type=3)
    matching_action["link"] = matching_action["link"].replace("'123'", "'124'")
    node["assets"]["753"]["6"]["124"]["owner_actions"] = [matching_action]
    assert goo_utils.parse_goo_value_metadata_from_node(node) is None

    del node["assets"]["753"]["6"]["124"]
    assert goo_utils.parse_goo_value_metadata_from_node(node) == {
        "app_id": "753",
        "item_type": 3,
        "border_color": 1,
        "context_id": "6",
        "asset_id": "123",
    }

    node["assets"]["753"]["6"]["123"]["owner_actions"] = [
        {"name": "Turn into Gems...", "link": "javascript:GetGooValue( bad )"},
    ]
    assert goo_utils.parse_goo_value_metadata_from_node(node) is None
    assert (
        goo_utils.parse_goo_value_metadata_from_node(node, expected_app_id="440")
        is None
    )


def test_parse_metadata_from_legacy_and_ssr_html() -> None:
    assert goo_utils.parse_goo_value_metadata_from_html(MOCK_LISTING_HTML) == {
        "app_id": "753",
        "item_type": 3,
        "border_color": 1,
        "context_id": "6",
        "asset_id": "123",
    }
    assert goo_utils.parse_goo_value_metadata_from_html(MOCK_LISTING_HTML_SSR) == {
        "app_id": "753",
        "item_type": 5,
        "border_color": 1,
        "context_id": "6",
        "asset_id": "123",
    }


def test_parse_metadata_from_html_rejects_conflicting_sources() -> None:
    assert (
        goo_utils.parse_goo_value_metadata_from_html(
            MOCK_LISTING_HTML + MOCK_LISTING_HTML_SSR,
        )
        is None
    )


def test_listing_details_metadata_requires_complete_matching_identity() -> None:
    details = {
        "item_type_no": 3,
        "goo_app_id": "753",
        "border_color_no": 1,
    }

    assert goo_utils.get_goo_value_metadata_from_listing_details("753-A", details) == {
        "app_id": "753",
        "item_type": 3,
        "border_color": 1,
    }
    assert (
        goo_utils.get_goo_value_metadata_from_listing_details("440-A", details) is None
    )

    for missing_field in ("item_type_no", "goo_app_id", "border_color_no"):
        incomplete = dict(details)
        del incomplete[missing_field]
        assert (
            goo_utils.get_goo_value_metadata_from_listing_details("753-A", incomplete)
            is None
        )


def test_cache_key_roundtrip_rejects_legacy_and_invalid_keys() -> None:
    metadata = {"app_id": "753", "item_type": 3, "border_color": 1}
    cache_key = goo_utils.get_goo_cache_key(metadata)

    assert cache_key == "753:3:1"
    assert goo_utils.parse_goo_cache_key(cache_key) == metadata
    for invalid_key in ("753", "753:3", "753:3:2", "x:3:1", "753:x:1"):
        assert goo_utils.parse_goo_cache_key(invalid_key) is None


def test_parse_goo_value_response_validates_schema_and_numbers() -> None:
    valid_payloads: list[tuple[Any, int]] = [
        ({"success": 1, "goo_value": "80"}, 80),
        ({"success": True, "goo_value": 100}, 100),
        ({"success": 1, "goo_value": 0}, 0),
    ]
    for payload, expected in valid_payloads:
        assert goo_utils.parse_goo_value_response(payload) == expected

    invalid_payloads: list[Any] = [
        None,
        [],
        {},
        {"success": 0, "goo_value": "80"},
        {"success": 1},
        {"success": 1, "goo_value": None},
        {"success": 1, "goo_value": True},
        {"success": 1, "goo_value": -1},
        {"success": 1, "goo_value": 1.5},
        {"success": 1, "goo_value": "not-a-number"},
    ]
    for payload in invalid_payloads:
        assert goo_utils.parse_goo_value_response(payload) is None


def test_metadata_validation_rejects_non_dicts_and_empty_action_ids() -> None:
    assert goo_utils.validate_goo_value_metadata(None) is None
    assert goo_utils.parse_goo_value_action(None) is None
    assert (
        goo_utils.parse_goo_value_action(
            "javascript:GetGooValue( '', '123', 753, 3, 1 )",
        )
        is None
    )
    assert (
        goo_utils.parse_goo_value_action(
            "javascript:GetGooValue( '6', '', 753, 3, 1 )",
        )
        is None
    )


def test_metadata_parsing_rejects_invalid_node_action_and_missing_markers() -> None:
    assert (
        goo_utils.parse_goo_value_metadata_from_node(
            {"owner_actions": [None]},
        )
        is None
    )
    assert goo_utils.parse_goo_value_metadata_from_script("var g_rgAssets = {}") is None
    assert goo_utils.parse_goo_value_metadata_from_ssr("<html></html>") is None


def test_metadata_parsing_rejects_invalid_legacy_and_ssr_sources() -> None:
    invalid_legacy = (
        "<script>var g_rgAssets = {invalid ; var g_rgListingInfo = {}</script>"
    )
    assert goo_utils.parse_goo_value_metadata_from_html(invalid_legacy) is None

    query_data = {
        "queries": [
            {
                "state": {
                    "data": {
                        "assets": {
                            "753": {
                                "6": {
                                    "123": {
                                        "owner_actions": [
                                            {
                                                "link": "javascript:GetGooValue( bad )",
                                            },
                                        ],
                                    },
                                },
                            },
                        },
                    },
                },
            },
        ],
    }
    invalid_ssr = (
        "<html><body><script>window.SSR.renderContext = "
        + json.dumps({"queryData": json.dumps(query_data)})
        + ";</script></body></html>"
    )
    assert goo_utils.parse_goo_value_metadata_from_html(invalid_ssr) is None


def test_asset_identity_is_validated_against_action_and_listing() -> None:
    asset = {
        "market_hash_name": "753-A",
        "classid": "class1",
        "instanceid": "instance1",
        "owner_actions": [make_action()],
    }
    node = {"assets": {"753": {"6": {"123": asset}}}}

    metadata = goo_utils.parse_goo_value_metadata_from_node(
        node,
        expected_listing_hash="753-A",
    )
    assert metadata is not None
    assert metadata["market_hash_name"] == "753-A"
    assert metadata["class_id"] == "class1"
    assert metadata["instance_id"] == "instance1"
    assert metadata["context_id"] == "6"
    assert metadata["asset_id"] == "123"

    assert (
        goo_utils.parse_goo_value_metadata_from_node(
            node,
            expected_listing_hash="753-B",
        )
        is None
    )

    mismatched_action = make_action()
    mismatched_action["link"] = mismatched_action["link"].replace("'6'", "'7'")
    asset["owner_actions"] = [mismatched_action]
    assert goo_utils.parse_goo_value_metadata_from_node(node) is None


def test_listing_details_reject_mismatched_or_incomplete_identity() -> None:
    details = {
        "item_type_no": 3,
        "goo_app_id": "753",
        "border_color_no": 1,
        "market_hash_name": "753-A",
        "class_id": "class1",
        "instance_id": "instance1",
        "context_id": "6",
        "asset_id": "123",
    }
    metadata = goo_utils.get_goo_value_metadata_from_listing_details("753-A", details)
    assert metadata is not None
    assert metadata["class_id"] == "class1"

    assert (
        goo_utils.get_goo_value_metadata_from_listing_details("753-B", details) is None
    )
    encoded = dict(details)
    encoded["market_hash_name"] = "753-A%3A-B"
    assert (
        goo_utils.get_goo_value_metadata_from_listing_details("753-A:-B", encoded)
        is not None
    )
    incomplete = dict(details)
    del incomplete["instance_id"]
    assert (
        goo_utils.get_goo_value_metadata_from_listing_details("753-A", incomplete)
        is None
    )
    unresolved = dict(details)
    unresolved["context_id"] = "%contextid%"
    assert (
        goo_utils.get_goo_value_metadata_from_listing_details("753-A", unresolved)
        is None
    )


def test_conflicting_asset_class_identity_is_rejected() -> None:
    first_action = make_action()
    second_action = make_action()
    second_action["link"] = second_action["link"].replace("'123'", "'124'")
    node = {
        "assets": {
            "753": {
                "6": {
                    "123": {
                        "classid": "class1",
                        "instanceid": "instance1",
                        "owner_actions": [first_action],
                    },
                    "124": {
                        "classid": "class2",
                        "instanceid": "instance1",
                        "owner_actions": [second_action],
                    },
                },
            },
        },
    }

    assert goo_utils.parse_goo_value_metadata_from_node(node) is None


def test_identity_field_types_and_template_resolution_are_validated() -> None:
    base = {"app_id": "753", "item_type": 3, "border_color": 1}
    for field, value in (
        ("class_id", True),
        ("class_id", []),
        ("market_hash_name", ""),
        ("context_id", None),
    ):
        candidate = dict(base)
        candidate[field] = value
        if value is None:
            assert goo_utils.validate_goo_value_metadata(candidate) is not None
        else:
            assert goo_utils.validate_goo_value_metadata(candidate) is None

    numeric_identity = dict(base, class_id=123, instance_id=456)
    metadata = goo_utils.validate_goo_value_metadata(numeric_identity)
    assert metadata is not None
    assert metadata["class_id"] == "123"
    assert metadata["instance_id"] == "456"

    template_node = {
        "contextid": "%contextid%",
        "assetid": "%assetid%",
        "owner_actions": [make_action()],
    }
    metadata = goo_utils.parse_goo_value_metadata_from_node(template_node)
    assert metadata is not None
    assert metadata["context_id"] == "6"
    assert metadata["asset_id"] == "123"


def test_malformed_node_identities_and_action_containers_fail_closed() -> None:
    invalid_nodes = [
        {"classid": [], "owner_actions": [make_action()]},
        {"contextid": "not-a-context", "owner_actions": [make_action()]},
        {"owner_actions": {}},
        {
            "assets": {
                "753": {
                    "6": {
                        "123": {
                            "appid": "440",
                            "owner_actions": [make_action()],
                        },
                    },
                },
            },
        },
        {
            "assets": {
                "not-an-app": {
                    "6": {"123": {"owner_actions": [make_action()]}},
                },
            },
        },
    ]
    for node in invalid_nodes:
        assert goo_utils.parse_goo_value_metadata_from_node(node) is None


def test_listing_details_require_resolved_context_asset_pair() -> None:
    details = {
        "item_type_no": 3,
        "goo_app_id": "753",
        "border_color_no": 1,
        "context_id": "6",
        "asset_id": "123",
    }
    missing_asset = dict(details)
    del missing_asset["asset_id"]
    assert (
        goo_utils.get_goo_value_metadata_from_listing_details("753-A", missing_asset)
        is None
    )
    malformed_context = dict(details, context_id="not-a-context")
    assert (
        goo_utils.get_goo_value_metadata_from_listing_details(
            "753-A",
            malformed_context,
        )
        is None
    )


def test_cache_freshness_and_entry_validation_reject_invalid_values() -> None:
    with pytest.raises(ValueError, match="finite and non-negative"):
        goo_utils.validate_cache_ttl(-1)
    with pytest.raises(ValueError, match="finite and non-negative"):
        goo_utils.validate_cache_ttl(float("nan"))

    assert goo_utils.is_cache_entry_fresh(None, None, 0.0)
    assert not goo_utils.is_cache_entry_fresh(None, 10, 0.0)
    assert not goo_utils.is_cache_entry_fresh(10, 10, float("nan"))
    assert not goo_utils.is_cache_entry_fresh(100, 10, 90.0)
    assert goo_utils.parse_goo_cache_entry("bad") is None
    assert goo_utils.parse_goo_cache_entry({"value": "bad", "fetched_at": 1}) is None
    assert goo_utils.parse_goo_cache_entry({"value": 1, "fetched_at": "bad"}) is None
    assert not goo_utils.is_valid_fetched_at(10**1000)
