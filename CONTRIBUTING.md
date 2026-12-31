# Contributing

## Setup

Python 3.12 or newer is required. Create and activate a virtual environment, then install the project and its development dependencies:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

All dependency pins live in `pyproject.toml`. The files `requirements.txt` and `requirements-dev.txt` are compatibility entry points for the same installation.

## Checks

Run the complete local check set before submitting a change:

```bash
ruff check .
ruff format --check .
mypy src market_*.py
pytest
pre-commit run --all-files
pre-commit run mypy --all-files --hook-stage manual
```

The manual mypy hook uses the activated development environment and the same production targets as CI.

Run the coverage checks with:

```bash
pytest --cov=./ --cov-report=xml
coverage report --include='src/*.py' --fail-under=95
coverage report --include='market_arbitrage.py,market_arbitrage_with_foil_cards.py,market_buzz_detector.py,market_gamble_detector.py' --fail-under=90
COVERAGE_FILE=/tmp/steam-market-coverage-branch pytest --cov=./ --cov-branch --cov-report=xml
COVERAGE_FILE=/tmp/steam-market-coverage-branch coverage report --include='src/*.py' --fail-under=93
COVERAGE_FILE=/tmp/steam-market-coverage-branch coverage report --include='market_arbitrage.py,market_arbitrage_with_foil_cards.py,market_buzz_detector.py,market_gamble_detector.py' --fail-under=90
```

The second run measures branches as well as statements. Its 93% `src/` threshold applies to combined statement/branch coverage and leaves headroom for interpreter-dependent differences; the original 95% statement-only gate remains separate. Codecov receives the branch-enabled XML from the second run.

CI also builds a wheel, installs it, and imports the CLI modules from outside the source tree.

## Tests

Tests use mocked HTTP endpoints and small synthetic fixtures generated in a temporary directory. They do not read or modify the tracked market snapshots under `data/`, and they do not contact Steam.

Test modules are split by source area under `tests/`. Shared response payloads and environment setup live in `tests/helpers.py`. Local HTTP mocks assert that every registered request is executed; rate-limit tests also assert request and cooldown ordering, including on-disk saves during cooldown. JSON tests cover non-finite Decimal rejection and temporary-file cleanup.

Goo-value tests use synthetic unowned listing pages in both legacy and SSR formats. They cover exact-action parsing, app-ID, border-color, context/asset and available class identity validation, distinct-asset conflicts, missing metadata, legacy and timestamped cache entries, malformed endpoint responses, per-listing unknown tracking, duplicate-key query deduplication, TTL expiry, bounded retries, request-exception recovery and exhaustion, `Retry-After` parsing (including naive dates) and delay caps, shared cooldown callbacks, compatibility-helper retries, failure reporting, and non-destructive failed refreshes. Offline workflow tests drive the real foil pipeline with mocked HTTP boundaries, including same-app invalid variants, fresh-cache reuse, and failed-refresh valuation suppression. Production goo lookups fail closed and use `(app_id, item_type, border_color)` cache keys.

Legacy cache migration is a separate opt-in command, `python -m src.migrate_goo_cache`, with required source, destination, and validated listing-details paths. It preserves the source, requires distinct paths, uses atomic no-clobber publication to protect existing destinations unless `--overwrite` is explicit, prefers explicit composite entries, and reports/skips conflicts and ambiguous mappings. Migration and its tests require hard-link support from the filesystem and mount driver: NTFS and common Linux filesystems are suitable, while FAT32/exFAT and unsupported network or object-storage mounts raise `OSError` rather than risking replacement. Tests use temporary files only, including direct conflicting candidates and a destination-creation race; neither tests nor the normal workflow run migration against tracked `data/` snapshots.

Run a focused module while developing:

```bash
pytest tests/test_market_order.py
```

## Data and credentials

Market snapshots under `data/` remain tracked. Review them for user-specific information before committing any intentional update. `personal_info.json` and `data/inventory_*.json` are ignored and must never be committed. Restrict credential-file permissions on POSIX systems with `chmod 600 personal_info.json`.

## Transaction safety

Transaction-capable entry points are dry-run by default. Real booster pack creation and market sales require an explicit flag:

- `market_arbitrage.py --automatically-create-then-sell-booster-packs`
- `python -m src.batch_create_packs --create-booster-packs`
- `python -m src.inventory_utils --create-then-sell-booster-pack`

These flags can spend money and list items for sale. Review the selected listings, prices, credentials, and confirmation requirements before using them.

Asset selection is fail-closed: zero or multiple eligible candidates skip the sale. Create-then-sell also requires valid before/after inventories and a unique new asset ID; explicit IDs are revalidated, and sold or confirmation-pending IDs are excluded from subsequent batch iterations.
