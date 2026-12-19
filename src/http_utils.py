# Shared HTTP helpers, to avoid duplicating the cookie/no-cookie request branches.

from typing import Any

import requests

from src.personal_info import update_and_save_cookie_to_disk_if_values_changed
from src.utils import TIMEOUT_IN_SECONDS, get_jar


def http_get(
    url: str,
    *,
    cookie: dict[str, str] | None = None,
    timeout: float = TIMEOUT_IN_SECONDS,
    **kwargs: Any,
) -> requests.Response:
    # Passing an empty cookie dict sends no Cookie header, so a single code path
    # handles both the secured and the unsecured cases.
    return requests.get(url, cookies=cookie, timeout=timeout, **kwargs)


def http_post(
    url: str,
    *,
    cookie: dict[str, str] | None = None,
    timeout: float = TIMEOUT_IN_SECONDS,
    **kwargs: Any,
) -> requests.Response:
    return requests.post(url, cookies=cookie, timeout=timeout, **kwargs)


def update_cookie_from_response(
    cookie: dict[str, str],
    resp_data: requests.Response | None,
) -> dict[str, str]:
    # Persist refreshed cookie values, but only for successful secured responses.
    if cookie and resp_data is not None and resp_data.ok:
        return update_and_save_cookie_to_disk_if_values_changed(
            cookie,
            get_jar(resp_data),
        )

    return cookie
