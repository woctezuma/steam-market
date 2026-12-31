from typing import Final

from src.market_types import RateLimits
from src.utils import get_cushioned_cooldown_in_seconds

# Steam locale and currency configuration.
# Prices are requested and displayed in EUR; adjust these constants to change locale.
STEAM_CURRENCY_CODE: Final[str] = "3"  # 3 = EUR
STEAM_CURRENCY_NUMERIC_CODE: Final[int] = 3
STEAM_COUNTRY_CODE: Final[str] = "FR"
STEAM_LANGUAGE: Final[str] = "english"
STEAM_ACCEPT_LANGUAGE: Final[str] = "fr,fr-FR;q=0.8,en-US;q=0.5,en;q=0.3"
CURRENCY_SYMBOL: Final[str] = "€"


def get_rate_limits(
    api_type: str,
    *,
    has_secured_cookie: bool = False,
) -> RateLimits:
    if has_secured_cookie:
        base_limits = {
            "market_order": {"queries": 50, "minutes": 1},
            "market_search": {"queries": 50, "minutes": 1},
            "market_listing": {"queries": 25, "minutes": 3},
        }
    else:
        base_limits = {
            "market_order": {"queries": 25, "minutes": 5},
            "market_search": {"queries": 25, "minutes": 5},
            "market_listing": {"queries": 25, "minutes": 5},
        }

    limits = base_limits[api_type]

    return {
        "max_num_queries": limits["queries"],
        "cooldown": get_cushioned_cooldown_in_seconds(num_minutes=limits["minutes"]),
    }
