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


class GooValueMetadataIdentity(TypedDict, total=False):
    market_hash_name: str
    class_id: str
    instance_id: str
    context_id: str
    asset_id: str


class GooValueMetadata(GooValueMetadataIdentity):
    app_id: str
    item_type: int
    border_color: int


class GooCacheEntry(TypedDict):
    value: int | None
    fetched_at: float


class ListingDetails(ItemNameId, total=False):
    item_type_no: int | None
    goo_app_id: str | None
    border_color_no: int | None
    market_hash_name: str | None
    class_id: str | None
    instance_id: str | None
    context_id: str | None
    asset_id: str | None
    fetched_at: float | None
    bid: Decimal
    ask: Decimal
    bid_volume: int
    ask_volume: int
