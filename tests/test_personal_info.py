import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import (
    personal_info,
)


class TestPersonalInfoMethods(unittest.TestCase):
    @staticmethod
    def test_cookie_values_are_never_printed() -> None:
        # Regression test: cookie values are session credentials and must stay secret.
        secret_cookie = {
            "steamLoginSecure": "secret-session-value",
            "sessionid": "secret-session-id",
        }

        buffer = io.StringIO()
        with (
            mock.patch(
                "src.personal_info.load_steam_cookie_from_disk",
                return_value=secret_cookie,
            ),
            contextlib.redirect_stdout(buffer),
        ):
            personal_info.get_cookie_dict(verbose=True)
            personal_info.update_cookie_dict(
                dict(secret_cookie),
                {"sessionid": "new-secret-value"},
                verbose=True,
            )

        output = buffer.getvalue()
        assert "secret-session-value" not in output
        assert "secret-session-id" not in output
        assert "new-secret-value" not in output


class TestPersonalInfoStorageMethods(unittest.TestCase):
    @staticmethod
    def test_save_and_load_cookie_roundtrip() -> None:
        cookie = {"steamLoginSecure": "value"}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "personal_info.json")

            assert personal_info.save_steam_cookie_to_disk(cookie, file_name) is True
            assert personal_info.load_steam_cookie_from_disk(file_name) == cookie

    @staticmethod
    def test_load_cookie_missing_file() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing_file = str(Path(tmp_dir) / "missing.json")

            assert personal_info.load_steam_cookie_from_disk(missing_file) == {}

    @staticmethod
    def test_save_empty_cookie_is_skipped() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "personal_info.json")

            assert personal_info.save_steam_cookie_to_disk({}, file_name) is False
            assert not Path(file_name).exists()

    @staticmethod
    def test_update_and_save_cookie_to_disk_if_values_changed() -> None:
        cookie = {"steamLoginSecure": "old", "sessionid": "abc"}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "personal_info.json")

            updated = personal_info.update_and_save_cookie_to_disk_if_values_changed(
                dict(cookie),
                {"steamLoginSecure": "new"},
                file_name_with_personal_info=file_name,
            )

            assert updated["steamLoginSecure"] == "new"
            assert personal_info.load_steam_cookie_from_disk(file_name) == updated

            unchanged = personal_info.update_and_save_cookie_to_disk_if_values_changed(
                dict(cookie),
                {"steamLoginSecure": "old"},
                file_name_with_personal_info=file_name,
            )

            assert unchanged == cookie

    @staticmethod
    def test_update_cookie_adds_allowed_fields_only() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "personal_info.json")
            updated = personal_info.update_and_save_cookie_to_disk_if_values_changed(
                {"steamLoginSecure": "old"},
                {"sessionid": "new", "browserid": "unrelated"},
                file_name_with_personal_info=file_name,
            )

            assert updated == {
                "steamLoginSecure": "old",
                "sessionid": "new",
            }
            assert personal_info.load_steam_cookie_from_disk(file_name) == updated


class TestPersonalInfoDeepMethods(unittest.TestCase):
    @staticmethod
    def test_get_steam_cookie_file_name() -> None:
        assert personal_info.get_steam_cookie_file_name().endswith(
            "personal_info.json",
        )

    @staticmethod
    def test_update_cookie_dict_with_new_field() -> None:
        assert personal_info.update_cookie_dict(
            {"a": "1"},
            {"b": "2"},
            verbose=True,
        ) == {"a": "1", "b": "2"}

    @staticmethod
    def test_main() -> None:
        personal_info.main()
