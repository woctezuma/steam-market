import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import pytest

from src import (
    json_utils,
)


class TestJsonUtilsMethods(unittest.TestCase):
    @staticmethod
    def test_save_and_load_json_roundtrip_with_decimal() -> None:
        data = {"price": Decimal("0.10"), "count": 3}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "nested" / "data.json")

            json_utils.save_json(data, file_name)

            loaded = json_utils.load_json(file_name)

        assert loaded == {"price": Decimal("0.1"), "count": 3}

    @staticmethod
    def test_save_json_preserves_decimal_precision() -> None:
        value = Decimal("0.123456789012345678901234567890")

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "data.json")
            json_utils.save_json({"value": value}, file_name)

            raw_content = Path(file_name).read_text(encoding="utf-8")
            loaded = json_utils.load_json(file_name)

        assert str(value) in raw_content
        assert loaded == {"value": value}

    @staticmethod
    def test_save_json_without_prettify() -> None:
        data = {"price": Decimal("0.10")}

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "data.json")

            json_utils.save_json(data, file_name, prettify=False)

            raw_content = Path(file_name).read_text(encoding="utf-8")
            assert "\n" not in raw_content

            assert json_utils.load_json(file_name) == {"price": Decimal("0.1")}

    @staticmethod
    def test_save_json_rejects_unserializable_values() -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_name = str(Path(tmp_dir) / "data.json")
            Path(file_name).write_text("original", encoding="utf-8")

            with pytest.raises(TypeError, match="not JSON serializable"):
                json_utils.save_json({"bad": {1, 2}}, file_name)

            assert Path(file_name).read_text(encoding="utf-8") == "original"
            assert list(Path(tmp_dir).iterdir()) == [Path(file_name)]

    @staticmethod
    def test_save_json_rejects_non_finite_decimals() -> None:
        for value in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
            with tempfile.TemporaryDirectory() as tmp_dir:
                file_name = str(Path(tmp_dir) / "data.json")
                Path(file_name).write_text("original", encoding="utf-8")

                with pytest.raises(ValueError, match="Non-finite Decimal"):
                    json_utils.save_json({"value": value}, file_name)

                assert Path(file_name).read_text(encoding="utf-8") == "original"
                assert list(Path(tmp_dir).iterdir()) == [Path(file_name)]
