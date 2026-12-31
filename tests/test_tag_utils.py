import unittest

from src import (
    tag_utils,
)


class TestTagUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_get_tag_drop_rate_str() -> None:
        assert tag_utils.get_tag_drop_rate_str() == "tag_droprate_0"
        assert tag_utils.get_tag_drop_rate_str(None) == "tag_droprate_0"
        assert tag_utils.get_tag_drop_rate_str("common") == "tag_droprate_0"
        assert tag_utils.get_tag_drop_rate_str("uncommon") == "tag_droprate_1"
        assert tag_utils.get_tag_drop_rate_str("rare") == "tag_droprate_2"
        assert tag_utils.get_tag_drop_rate_str("extraordinary") == "tag_droprate_3"
