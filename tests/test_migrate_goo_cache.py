import json
import tempfile
from pathlib import Path
from unittest import mock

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

        skipped: list[str] = []
        migrated = migrate_legacy_goo_cache(
            str(source),
            str(destination),
            listing_details,
            skipped=skipped,
        )

        assert migrated == {"1:15:1": 100, "3:15:1": 50}
        assert any("ambiguous" in message for message in skipped)
        assert any("invalid or unknown" in message for message in skipped)
        assert any("invalid legacy app ID" in message for message in skipped)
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


def test_migration_explicit_composite_value_wins_regardless_of_order() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        root = Path(tmp_dir)
        details = {"1-A": make_details("1")}
        for name, payload in (
            ("composite-first", {"1:15:1": 50, "1": 100}),
            ("legacy-first", {"1": 100, "1:15:1": 50}),
        ):
            source = root / f"{name}.json"
            destination = root / f"{name}-out.json"
            source.write_text(json.dumps(payload), encoding="utf-8")
            conflicts: list[str] = []
            result = migrate_legacy_goo_cache(
                str(source),
                str(destination),
                details,
                conflicts=conflicts,
            )
            assert result == {"1:15:1": 50}
            assert conflicts


def test_migration_protects_existing_destination_unless_overwrite_is_explicit() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        root = Path(tmp_dir)
        source = root / "source.json"
        destination = root / "destination.json"
        source.write_text(json.dumps({"1": 100}), encoding="utf-8")
        destination.write_text(json.dumps({"old": 1}), encoding="utf-8")
        details = {"1-A": make_details("1")}

        with pytest.raises(FileExistsError, match="overwrite"):
            migrate_legacy_goo_cache(str(source), str(destination), details)
        assert json.loads(destination.read_text(encoding="utf-8")) == {"old": 1}

        result = migrate_legacy_goo_cache(
            str(source),
            str(destination),
            details,
            overwrite=True,
        )
        assert result == {"1:15:1": 100}
        assert json.loads(destination.read_text(encoding="utf-8")) == result


def test_migration_no_overwrite_is_atomic_when_destination_appears_during_read() -> (
    None
):
    with tempfile.TemporaryDirectory() as tmp_dir:
        root = Path(tmp_dir)
        source = root / "source.json"
        destination = root / "destination.json"
        source.write_text(json.dumps({"1": 100}), encoding="utf-8")
        concurrent_payload = json.dumps({"new": 1})

        def create_destination_then_load(_file_name: str) -> dict[str, object]:
            destination.write_text(concurrent_payload, encoding="utf-8")
            return {"1": 100}

        with (
            mock.patch(
                "src.migrate_goo_cache.load_json",
                side_effect=create_destination_then_load,
            ),
            pytest.raises(FileExistsError, match="overwrite"),
        ):
            migrate_legacy_goo_cache(
                str(source),
                str(destination),
                {"1-A": make_details("1")},
            )

        assert destination.read_text(encoding="utf-8") == concurrent_payload
        assert {path.name for path in root.iterdir()} == {
            source.name,
            destination.name,
        }


def test_migration_preserves_timestamps_on_explicit_composite_entries() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        root = Path(tmp_dir)
        source = root / "source.json"
        destination = root / "destination.json"
        source.write_text(
            json.dumps({"1:15:1": {"value": 50, "fetched_at": 10.0}}),
            encoding="utf-8",
        )
        result = migrate_legacy_goo_cache(str(source), str(destination), {})
        assert result == {"1:15:1": 50}
        assert json.loads(destination.read_text(encoding="utf-8")) == {
            "1:15:1": {"value": 50, "fetched_at": 10.0},
        }


def test_migration_reports_invalid_entries_and_conflicting_candidates() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        root = Path(tmp_dir)
        source = root / "source.json"
        destination = root / "destination.json"
        source.write_text(
            json.dumps(
                {
                    "1:15:1": {"value": "bad", "fetched_at": 10},
                    "1": 100,
                    "2": 200,
                },
            ),
            encoding="utf-8",
        )
        skipped: list[str] = []
        conflicts: list[str] = []
        with mock.patch(
            "src.migrate_goo_cache._legacy_cache_key_for_app_id",
            return_value="1:15:1",
        ):
            result = migrate_legacy_goo_cache(
                str(source),
                str(destination),
                {},
                conflicts=conflicts,
                skipped=skipped,
            )

        assert result == {}
        assert any("invalid composite" in message for message in skipped)
        assert conflicts


def test_migration_reports_duplicate_equivalent_candidates() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        root = Path(tmp_dir)
        source = root / "source.json"
        destination = root / "destination.json"
        source.write_text(json.dumps({"1": 100, "2": 100}), encoding="utf-8")
        skipped: list[str] = []
        with mock.patch(
            "src.migrate_goo_cache._legacy_cache_key_for_app_id",
            return_value="1:15:1",
        ):
            result = migrate_legacy_goo_cache(
                str(source),
                str(destination),
                {},
                skipped=skipped,
            )

        assert result == {"1:15:1": 100}
        assert any("duplicate equivalent" in message for message in skipped)


def test_migration_rejects_conflicting_legacy_candidates() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        root = Path(tmp_dir)
        source = root / "source.json"
        destination = root / "destination.json"
        source.write_text(json.dumps({"1": 100, "2": 200}), encoding="utf-8")
        conflicts: list[str] = []

        with mock.patch(
            "src.migrate_goo_cache._legacy_cache_key_for_app_id",
            return_value="1:15:1",
        ):
            result = migrate_legacy_goo_cache(
                str(source),
                str(destination),
                {},
                conflicts=conflicts,
            )

        assert result == {}
        assert len(conflicts) == 1
        assert "conflicting legacy entries (1, 2)" in conflicts[0]
        assert json.loads(destination.read_text(encoding="utf-8")) == {}


def test_migration_reports_non_string_keys_and_cli_reports() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        root = Path(tmp_dir)
        source = root / "source.json"
        destination = root / "destination.json"
        listing_details = root / "listing_details.json"
        listing_details.write_text("{}", encoding="utf-8")
        skipped: list[str] = []
        with mock.patch(
            "src.migrate_goo_cache.load_json",
            return_value={1: 100},
        ):
            migrate_legacy_goo_cache(
                str(source),
                str(destination),
                {},
                skipped=skipped,
            )
        assert skipped == ["non-string cache key"]

        source.write_text(
            json.dumps({"1:15:1": 50, "1": 100, "2": 200, "bad": 1}),
            encoding="utf-8",
        )
        listing_details.write_text(
            json.dumps(
                {
                    "1-A": make_details("1"),
                    "2-A": make_details("2", item_type=15),
                    "2-B": make_details("2", item_type=16),
                },
            ),
            encoding="utf-8",
        )
        with mock.patch("builtins.print") as print_mock:
            assert main(
                [
                    "--source",
                    str(source),
                    "--destination",
                    str(root / "cli-output.json"),
                    "--listing-details",
                    str(listing_details),
                ],
            )
        messages = [call.args[0] for call in print_mock.call_args_list]
        assert any(message.startswith("Conflict:") for message in messages)
        assert any(message.startswith("Skipped:") for message in messages)
