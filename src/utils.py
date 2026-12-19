import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import requests

from src.tag_utils import get_tag_drop_rate_str

TIMEOUT_IN_SECONDS = 5
SEARCH_TIMEOUT_IN_SECONDS = 3 * TIMEOUT_IN_SECONDS
LISTING_TIMEOUT_IN_SECONDS = 3 * TIMEOUT_IN_SECONDS


def get_jar(resp_data: requests.Response) -> dict[str, str]:
    return resp_data.cookies.get_dict()


def parse_ssr_query_data(html_doc: str) -> Any:
    # Since the 2026 market redesign, market pages embed a dehydrated react-query cache:
    #   window.SSR.renderContext = {"queryData": "{\"queries\":[...]}"}
    # The cache is a JSON-encoded string, so quotes arrive escaped in the raw HTML.
    for separator in (":", "="):
        match = re.search(
            r'"queryData"\s*' + separator + r'\s*"((?:[^"\\]|\\.)*)"',
            html_doc,
        )
        if match is None:
            continue
        try:
            inner_json = json.loads(f'"{match.group(1)}"')
            return json.loads(inner_json)
        except (json.JSONDecodeError, TypeError):
            return None

    return None


def iter_json_values(node: Any) -> Iterator[Any]:
    yield node

    if isinstance(node, dict):
        for value in node.values():
            yield from iter_json_values(value)
    elif isinstance(node, list):
        for item in node:
            yield from iter_json_values(item)


def find_first_value_for_key(node: Any, key: str) -> Any:
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for value in node.values():
            found = find_first_value_for_key(value, key)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = find_first_value_for_key(item, key)
            if found is not None:
                return found

    return None


def find_first_string_containing(node: Any, needle: str) -> str | None:
    for value in iter_json_values(node):
        if isinstance(value, str) and needle in value:
            return value

    return None


def get_cushioned_cooldown_in_seconds(num_minutes: int) -> int:
    num_seconds = num_minutes * 60
    cushion_in_seconds = 10

    return num_seconds + cushion_in_seconds


def get_data_folder() -> str:
    return "data/"


def get_data_file_name(file_name: str) -> str:
    # Parent folders are created on demand by save_json().
    return str(Path(get_data_folder()) / file_name)


def get_badge_creation_file_name(*, from_javascript: bool = False) -> str:
    file_name = "booster_game_creator"

    if from_javascript:
        file_name += "_from_javascript"

    file_name += ".txt"

    return get_data_file_name(file_name)


def get_steam_card_exchange_file_name() -> str:
    return get_data_file_name("steam_card_exchange.json")


def get_listing_output_file_name_suffix(
    tag_drop_rate_str: str | None = None,
    rarity: str | None = None,
) -> str:
    if tag_drop_rate_str is None:
        tag_drop_rate_str = get_tag_drop_rate_str(rarity=rarity)

    if tag_drop_rate_str == get_tag_drop_rate_str(rarity="common"):
        suffix = ""
    else:
        suffix = f"_rarity_{tag_drop_rate_str}"

    return suffix


def get_listing_output_file_name_for_profile_backgrounds(
    tag_drop_rate_str: str | None = None,
    rarity: str | None = None,
) -> str:
    suffix = get_listing_output_file_name_suffix(
        tag_drop_rate_str=tag_drop_rate_str,
        rarity=rarity,
    )

    return get_data_file_name(f"listings_for_profile_backgrounds{suffix}.json")


def get_listing_output_file_name_for_emoticons(
    tag_drop_rate_str: str | None = None,
    rarity: str | None = None,
) -> str:
    suffix = get_listing_output_file_name_suffix(
        tag_drop_rate_str=tag_drop_rate_str,
        rarity=rarity,
    )

    return get_data_file_name(f"listings_for_emoticons{suffix}.json")


def get_listing_output_file_name_for_foil_cards() -> str:
    return get_data_file_name("listings_for_foil_cards.json")


def get_listing_output_file_name() -> str:
    return get_data_file_name("listings.json")


def get_listing_details_output_file_name_for_profile_backgrounds() -> str:
    return get_data_file_name("listing_details_for_profile_backgrounds.json")


def get_listing_details_output_file_name_for_emoticons() -> str:
    return get_data_file_name("listing_details_for_emoticons.json")


def get_listing_details_output_file_name_for_foil_cards() -> str:
    return get_data_file_name("listing_details_for_foil_cards.json")


def get_listing_details_output_file_name() -> str:
    return get_data_file_name("listing_details.json")


def get_goo_details_file_name_for_foil_cards() -> str:
    return get_data_file_name("goo_details_for_foil_cards.json")


def get_sack_of_gems_listing_file_name() -> str:
    return get_data_file_name("listing_sack_of_gems.json")


def get_market_order_file_name_for_profile_backgrounds() -> str:
    return get_data_file_name("market_orders_for_profile_backgrounds.json")


def get_market_order_file_name_for_emoticons() -> str:
    return get_data_file_name("market_orders_for_emoticons.json")


def get_market_order_file_name() -> str:
    return get_data_file_name("market_orders.json")


def get_next_creation_time_file_name() -> str:
    return get_data_file_name("next_creation_times.json")


def main() -> bool:
    for file_name in (
        get_badge_creation_file_name(from_javascript=False),
        get_badge_creation_file_name(from_javascript=True),
        get_listing_output_file_name(),
        get_sack_of_gems_listing_file_name(),
        get_market_order_file_name(),
        get_next_creation_time_file_name(),
        get_listing_details_output_file_name(),
    ):
        print(file_name)

    return True


def convert_listing_hash_to_app_id(listing_hash: str) -> str:
    return listing_hash.split("-", maxsplit=1)[0]


def get_listing_hash_suffix() -> str:
    return " Booster Pack"


def convert_listing_hash_to_app_name(listing_hash: str) -> str:
    tokens = listing_hash.split("-", maxsplit=1)

    if len(tokens) < 2:
        error_message = (
            f"Invalid listing hash (expected '<app_id>-<app_name>'): {listing_hash}"
        )
        raise ValueError(error_message)

    app_name = tokens[1]

    return app_name.removesuffix(get_listing_hash_suffix())


def convert_to_listing_hash(
    app_id: str,
    app_name: str,
    listing_hash_suffix: str | None = None,
) -> str:
    if listing_hash_suffix is None:
        listing_hash_suffix = get_listing_hash_suffix()

    return f"{app_id}-{app_name}{listing_hash_suffix}"


def get_steamcardexchange_url(app_id: str) -> str:
    # This page shows the number of cards, and provides links to the store page and the market pages.
    # NB: this allows to compute the crafting cost of a booster pack costs, as an amount of gems equal to 6000/num_cards
    return f"https://www.steamcardexchange.net/index.php?gamepage-appid-{app_id}"


def get_steam_store_url(app_id: str) -> str:
    return f"https://store.steampowered.com/app/{app_id}/"


def get_category_name_for_booster_packs() -> str:
    return "booster packs"


def get_category_name_for_profile_backgrounds() -> str:
    return "profile backgrounds"


def get_category_name_for_emoticons() -> str:
    return "emoticons"


def get_bullet_point_for_display(*, use_numbered_bullet_points: bool = False) -> str:
    # Return a string, which consists of a bullet point followed by three spaces, to display lists in Markdown format.
    #
    # NB: if the list of bullet points is long, Numbered bullet points improve readability on GitHub Gist.

    bullet_point_character = "1." if use_numbered_bullet_points else "*"

    three_spaces_indentation = "   "

    return f"{bullet_point_character}{three_spaces_indentation}"


if __name__ == "__main__":
    main()
