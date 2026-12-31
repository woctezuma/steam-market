from decimal import Decimal
from typing import TypedDict


class RateLimits(TypedDict):
    max_num_queries: int
    cooldown: int


class Listing(TypedDict):
    sell_listings: int | None
    sell_price: int
    sell_price_text: str | None


class SearchResultItem(Listing):
    hash_name: str


class SearchResults(TypedDict, total=False):
    total_count: int | None
    results: list[SearchResultItem]


class ItemNameId(TypedDict, total=False):
    item_nameid: int | None
    is_marketable: bool | None


class GooValueMetadata(TypedDict):
    app_id: str
    item_type: int
    border_color: int


class ListingDetails(ItemNameId, total=False):
    item_type_no: int | None
    goo_app_id: str | None
    border_color_no: int | None
    bid: Decimal
    ask: Decimal
    bid_volume: int
    ask_volume: int
