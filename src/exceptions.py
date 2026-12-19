# Specific exception types, instead of using 'raise AssertionError' for control flow.


class SteamMarketError(Exception):
    """Base class for all steam-market errors."""


class MissingCookieError(SteamMarketError):
    """A secured Steam cookie is required for this operation."""


class RateLimitError(SteamMarketError):
    """Steam rate-limited the requests."""


class UnexpectedResponseError(SteamMarketError):
    """Steam returned an unexpected response."""


class MissingDataError(SteamMarketError):
    """Required data is missing."""


class MaxConsecutiveFailuresError(SteamMarketError):
    """Too many consecutive request failures."""
