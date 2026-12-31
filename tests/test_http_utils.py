import unittest

import requests
import responses

from src import (
    http_utils,
)


class TestHttpUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_update_cookie_from_response_without_response() -> None:
        cookie = {"sessionid": "abc"}

        assert http_utils.update_cookie_from_response(cookie, None) is cookie

    @staticmethod
    def test_update_cookie_from_response_without_new_values() -> None:
        with responses.RequestsMock(assert_all_requests_are_fired=True) as local_mock:
            local_mock.add(responses.GET, "https://steamcommunity.com/", status=200)

            resp_data = requests.get("https://steamcommunity.com/", timeout=5)

        cookie = {"sessionid": "abc"}

        assert http_utils.update_cookie_from_response(dict(cookie), resp_data) == cookie
