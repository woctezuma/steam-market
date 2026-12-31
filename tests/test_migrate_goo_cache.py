import json
import tempfile
from pathlib import Path

import pytest

from src.migrate_goo_cache import main, migrate_legacy_goo_cache


def make_details(app_id: str, item_type: int = 15) -> dict[str, object]:
    return {
        "item_type_no": item_type,
        "goo_app_id": app_id,
        "border_color_no": 1,
    }


def test_migration_is_opt_in_unambiguous_and_preserves_source() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        source = Path(tmp_dir) / "source.json"
        destination = Path(tmp_dir) / "destination.json"
        source_payload = {
            "1": 100,
            "2": 200,
            "3:15:1": 50,
            "4": None,
            "not-an-app": 500,
        }
        source.write_text(json.dumps(source_payload), encoding="utf-8")
        original_source = source.read_bytes()
        listing_details = {
            "1-A": make_details("1"),
            "1-B": make_details("1"),
            "2-A": make_details("2", item_type=15),
            "2-B": make_details("2", item_type=16),
        }

        migrated = migrate_legacy_goo_cache(
            str(source),
            str(destination),
            listing_details,
        )

        assert migrated == {"1:15:1": 100, "3:15:1": 50}
        assert json.loads(destination.read_text(encoding="utf-8")) == migrated
        assert source.read_bytes() == original_source


def test_migration_rejects_in_place_and_invalid_source() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        source = Path(tmp_dir) / "source.json"
        source.write_text("{}", encoding="utf-8")
        with pytest.raises(ValueError, match="must be different"):
            migrate_legacy_goo_cache(str(source), str(source), {})

        source.write_text("[]", encoding="utf-8")
        with pytest.raises(TypeError, match="JSON object"):
            migrate_legacy_goo_cache(
                str(source),
                str(Path(tmp_dir) / "destination.json"),
                {},
            )


def test_migration_cli_requires_explicit_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        source = Path(tmp_dir) / "source.json"
        destination = Path(tmp_dir) / "destination.json"
        listing_details = Path(tmp_dir) / "listing_details.json"
        source.write_text(json.dumps({"1": 100}), encoding="utf-8")
        listing_details.write_text(
            json.dumps({"1-A": make_details("1")}),
            encoding="utf-8",
        )

        assert main(
            [
                "--source",
                str(source),
                "--destination",
                str(destination),
                "--listing-details",
                str(listing_details),
            ],
        )
        assert json.loads(destination.read_text(encoding="utf-8")) == {"1:15:1": 100}


def test_migration_cli_rejects_non_object_listing_details() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        source = Path(tmp_dir) / "source.json"
        listing_details = Path(tmp_dir) / "listing_details.json"
        source.write_text("{}", encoding="utf-8")
        listing_details.write_text("[]", encoding="utf-8")

        with pytest.raises(TypeError, match="JSON object"):
            main(
                [
                    "--source",
                    str(source),
                    "--destination",
                    str(Path(tmp_dir) / "destination.json"),
                    "--listing-details",
                    str(listing_details),
                ],
            )
