import datetime
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

import pytest

from src import (
    creation_time_utils,
)


class TestCreationTimeUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_main() -> None:
        assert creation_time_utils.main() is True

    @staticmethod
    def test_determine_whether_a_booster_pack_can_be_crafted() -> None:
        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": None},
            )
            is True
        )

        two_days_ago = creation_time_utils.get_formatted_current_time(delay_in_days=-2)
        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": two_days_ago},
            )
            is True
        )


class TestCreationTimeUtilsParsingMethods(unittest.TestCase):
    @staticmethod
    def test_get_time_struct_from_str() -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            time_struct = creation_time_utils.get_time_struct_from_str(
                "14 Sep @ 10:48pm",
            )

        assert time_struct.year == 1900
        assert (
            time_struct.month,
            time_struct.day,
            time_struct.hour,
            time_struct.minute,
        ) == (9, 14, 22, 48)

    @staticmethod
    def test_get_time_struct_from_str_with_current_year() -> None:
        time_struct = creation_time_utils.get_time_struct_from_str(
            "14 Sep @ 10:48pm",
            use_current_year=True,
        )

        assert time_struct.year == creation_time_utils.get_current_time().year

    @staticmethod
    def test_prepend_year_to_time_as_str() -> None:
        assert (
            creation_time_utils.prepend_year_to_time_as_str(
                "14 Sep @ 10:48pm",
                year_to_prepend=2026,
            )
            == "2026 14 Sep @ 10:48pm"
        )

    @staticmethod
    def test_cooldown_durations() -> None:
        assert creation_time_utils.get_crafting_cooldown_duration_in_days() == 1
        assert creation_time_utils.get_crafting_cooldown_duration_in_seconds() == 86400

    @staticmethod
    def test_load_next_creation_time_data_missing_file() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing_file = str(Path(tmp_dir) / "missing.json")

            assert creation_time_utils.load_next_creation_time_data(missing_file) == {}

    @staticmethod
    def test_determine_whether_a_booster_pack_can_be_crafted_within_cooldown() -> None:
        current_time = datetime.datetime(2026, 6, 1, 12, 0, tzinfo=datetime.UTC)

        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": "01 Jun @ 11:00am"},
                current_time,
            )
            is True
        )
        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": "01 Jun @ 01:00pm"},
                current_time,
            )
            is False
        )

    @staticmethod
    def test_determine_whether_a_booster_pack_can_be_crafted_at_exact_time() -> None:
        current_time = datetime.datetime(2026, 6, 1, 12, 0, tzinfo=datetime.UTC)

        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": "01 Jun @ 12:00pm"},
                current_time,
            )
            is True
        )

    @staticmethod
    def test_determine_whether_a_booster_pack_can_be_crafted_new_year_edge() -> None:
        current_time = datetime.datetime(2026, 12, 31, 23, 0, tzinfo=datetime.UTC)

        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": "01 Jan @ 12:00am"},
                current_time,
            )
            is False
        )


class TestCreationTimeUtilsDeepMethods(unittest.TestCase):
    @staticmethod
    def test_fill_in_badges_with_next_creation_times_loaded_from_disk() -> None:
        with mock.patch(
            "src.creation_time_utils.load_next_creation_time_data",
            return_value={"1": "new_time"},
        ):
            badge_data = {
                "1": {"name": "A", "next_creation_time": None},
                "2": {"name": "B", "next_creation_time": None},
            }

            filled = creation_time_utils.fill_in_badges_with_next_creation_times_loaded_from_disk(
                badge_data,
            )

            assert filled["1"]["next_creation_time"] == "new_time"
            assert filled["2"]["next_creation_time"] is None

            filled = creation_time_utils.fill_in_badges_with_next_creation_times_loaded_from_disk(
                {"1": {"name": "A", "next_creation_time": "old_time"}},
            )

            assert filled["1"]["next_creation_time"] == "new_time"

    @staticmethod
    def test_get_time_struct_from_str_leap_year() -> None:
        with mock.patch(
            "src.creation_time_utils.get_current_time",
            return_value=datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC),
        ):
            time_struct = creation_time_utils.get_time_struct_from_str(
                "29 Feb @ 12:00pm",
            )

        assert (time_struct.year, time_struct.month, time_struct.day) == (2024, 2, 29)

        with (
            mock.patch(
                "src.creation_time_utils.get_current_time",
                return_value=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
            ),
            pytest.raises(
                ValueError, match=r"day is out of range|day 29 must be in range"
            ),
        ):
            creation_time_utils.get_time_struct_from_str("29 Feb @ 12:00pm")

    @staticmethod
    def test_determine_whether_a_booster_pack_can_be_crafted_last_year() -> None:
        current_time = datetime.datetime(2026, 6, 1, 12, 0, tzinfo=datetime.UTC)

        assert (
            creation_time_utils.determine_whether_a_booster_pack_can_be_crafted(
                {"next_creation_time": "14 Sep @ 10:48pm"},
                current_time,
            )
            is True
        )

    @staticmethod
    def test_get_formatted_time_and_timestamp() -> None:
        date = datetime.datetime(2026, 9, 14, 22, 48, tzinfo=datetime.UTC)

        assert creation_time_utils.get_formatted_time(date) == "14 Sep @ 10:48PM"
        assert (
            creation_time_utils.to_timestamp(
                datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
            )
            == 1767225600
        )
