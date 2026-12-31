# Steam Market


[![Build status][build-image]][build]
[![Code coverage][codecov-image]][codecov]
[![Code Quality][codacy-image]][codacy]

This repository contains Python code to find arbitrages on the Steam Market.

![Cover: ranking of market arbitrages](https://github.com/woctezuma/steam-market/wiki/img/rBxZxHX.png)

Arbitrages could consist in:
-   [purchasing gems][sack-of-gems] to craft booster packs, which are then immediately sold for more than their crafting cost,
-   purchasing items, typically foil cards, which are then immediately turned into more gems than they are worth,
-   purchasing games in order to produce the corresponding booster packs, with profit greater than the game price,
-   turning normal cards into badges, based on the expected value, to create items worth more than the badge cost.

## Requirements

-   Install the latest version of [Python 3.X](https://www.python.org/downloads/) (at least version 3.12; versions 3.12, 3.13, 3.14 and 3.15 are covered by the CI test matrix).
-   Install the required packages:

```bash
python -m pip install .
```

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development installation, tests, lint, type checks, coverage gates, and pre-commit commands. Version pins are centralized in `pyproject.toml`; the requirements files are compatibility entry points.

## Data acquisition

### Cookie

To relax the rate limits enforced by Steam API, fill in your cookie information in a file called `personal_info.json`:

<details><summary>How to fill in your cookie information</summary>
<p>

1. To do so, make sure you are connected to your Steam account on a Steam Community page, e.g. [Steam Market](https://steamcommunity.com/market/).<br/> 
  ![steam community](https://github.com/woctezuma/steam-market/wiki/img/K0P9Uxu.png)

2. Press `<Shift-F9>` in your web browser to access the storage section of the developer tools.<br/>
  ![storage section](https://github.com/woctezuma/steam-market/wiki/img/xGfyU7r.png)
    
3. Use the filtering option (in the top right of the storage section) to find the cookie value for `steamLoginSecure`.<br/>
  ![filter for steamLoginSecure](https://github.com/woctezuma/steam-market/wiki/img/YhlPlUy.png)    
    
4. Copy-paste this cookie value into a new file called `personal_info.json`, which will be read by [`src/personal_info.py`](src/personal_info.py).<br/>
    ```json
    {
      "steamLoginSecure": "PASTE_YOUR_COOKIE_VALUE_HERE"
    }  
    ```

    This file contains session credentials: it is listed in `.gitignore` and must never be committed.
    On POSIX systems, restrict its permissions after creating it:

    ```bash
    chmod 600 personal_info.json
    ```

</p>
</details>

> **NB**: In the future, if you notice that the program bugs out due to seemingly very strict rate limits, then it may
be a sign that the cookie value tied to your session has changed.
In this case, try to fill in your cookie information with its new value.

> **NB²**: If you want to automate the creation and sale of booster packs, you may need:
> 1. to have a [mobile authenticator app](https://github.com/Jessecar96/SteamDesktopAuthenticator) running in the background and auto-confirming market transactions,
> 2. to fill in more cookie information.
I have been using the following entries, but you might not need to use all of them. Except for `browserid`, values need to be updated from time to time.
>    ```json
>    {
>      "browserid": "PASTE_YOUR_COOKIE_VALUE_HERE",
>      "steamDidLoginRefresh": "PASTE_YOUR_COOKIE_VALUE_HERE",
>      "sessionid": "PASTE_YOUR_COOKIE_VALUE_HERE",
>      "steamLoginSecure": "PASTE_YOUR_COOKIE_VALUE_HERE"
>    }
>    ```

### Gem cost for crafting Booster Packs

To have access to the gem cost for crafting Booster Packs, refresh the local copy of [the Booster Creation webpage](https://steamcommunity.com/tradingcards/boostercreator/) with:

```bash
python -m src.update_booster_game_creator
```

This downloads the webpage, extracts the pack list initialized by `CBoosterCreatorPage.Init`, and writes it to `data/booster_game_creator_from_javascript.txt` (existing `#` header lines are preserved).
Packs unavailable because they were crafted less than 24 hours ago are kept on purpose: their `next_creation_time` is read by [`src/parsing_utils.py`](src/parsing_utils.py), so no manual clean-up is needed.

<details><summary>Manual alternative</summary>
<p>

1. Press `<Ctrl-U>` to display the HTML code of [the Booster Creation webpage](https://steamcommunity.com/tradingcards/boostercreator/). 

2. At the end of the HTML code, find and copy the line below `CBoosterCreatorPage.Init`:<br/>
![javascript list of games](https://github.com/woctezuma/steam-market/wiki/img/JBxJue8.png)
    
3. Paste the line to `data/booster_game_creator_from_javascript.txt`.

</p>
</details>

## Usage

-   To look for games which i) have high bids for their booster packs, and ii) which I may not own yet, run:

```bash
python market_buzz_detector.py
```

-   To look for potentially profitable gambles on profile backgrounds and emoticons of "Common" rarity, run:

```bash
python market_gamble_detector.py
```

-   To find market arbitrages, e.g. sell a pack for more (fee excluded) than the cost to craft it (fee included), run:

```bash
python market_arbitrage.py
```

-   To find market arbitrages with foil cards, e.g. buy a foil card to turn it into more gems than its cost, run:

```bash
python market_arbitrage_with_foil_cards.py
```

### Command-line options

Each script accepts command-line flags; run `<script> --help` for the full list, including defaults and units.
Boolean flags can be negated with a `--no-` prefix. Prices ending in `_in_cents` are denominated in cents; other monetary inputs are in euros. For instance:

```bash
# Find arbitrages (dry-run by default: no booster pack is crafted or sold):
python market_arbitrage.py --profit-threshold 0.05

# Opt in to automatically crafting and selling booster packs (real market transactions):
python market_arbitrage.py --automatically-create-then-sell-booster-packs

# Quick check of booster packs with a track record:
python market_arbitrage.py --quick-check-with-tracked-booster-packs
```

All transaction-capable entry points are dry-run by default. Real booster pack creation and market sales require an explicit opt-in:

```bash
# Dry-run defaults:
python -m src.batch_create_packs
python -m src.inventory_utils

# Opt in to real transactions (these can spend money and list items for sale):
python -m src.batch_create_packs --create-booster-packs
python -m src.inventory_utils --create-then-sell-booster-pack
```

Sales fail closed when an asset ID is missing or ambiguous. Create-then-sell requires valid before/after inventories and exactly one new eligible asset ID; explicit IDs are validated against eligible candidates, and assets sold or awaiting confirmation are excluded from later sales in the same batch.

### Goo-value safety for unowned listings

For unowned market listings, the foil workflow reads the exact listing's `GetGooValue` owner action from legacy `g_rgAssets` data or the SSR query data. It validates the action's app ID, item type, border color, context ID, and asset ID, and requires consistent metadata across the actions found on the page. When available, `market_hash_name`, `classid`, and `instanceid` must also agree with the containing asset and requested listing. Distinct resolved asset identities on a page are treated as conflicting, even when their goo tuple matches. Missing, malformed, or conflicting metadata skips only the affected listing instead of guessing item type `2`, inferring a border color from `is_foil`, or suppressing other listings for the same app.

Goo values are cached by `(app_id, item_type, border_color)`, so listings with different metadata cannot share a cached value. Legacy app-only cache entries are ignored for lookups. Endpoint responses are accepted only when they contain a successful status and a non-negative integer `goo_value` (numeric strings are accepted). Unknown and unreliable results are tracked per listing hash, not per app ID.

A cold cache can require one rate-limited listing-page request per eligible item because each page must be validated independently. Goo endpoint queries are deduplicated by their complete composite metadata key and use one shared limiter across the metadata and goo phases; duplicate listings with the same key cause only one endpoint query. Transient network errors and HTTP 429/5xx responses receive bounded exponential-backoff retries (`--max-retries` and `--retry-backoff-seconds`), while malformed successful responses are not retried. Valid `Retry-After` delta-seconds and HTTP-date headers increase the delay when present, with every computed retry delay capped at 300 seconds (five minutes). At most five retries are allowed, and the compatibility goo helper uses the same retrying, rate-limited procedure. A final failure does not abort the remaining listings.

Cached listing metadata and goo values have a default TTL of 24 hours. Use `--goo-data-ttl-seconds` to change it, or `0` to make every entry expire. `--refresh-goo-data` forces an immediate refresh of both caches. Legacy integer cache values remain readable; successful refreshes write `{ "value": ..., "fetched_at": ... }` entries, while untouched entries retain their existing representation. Missing timestamps are stale when TTL is enabled.

A failed refresh preserves the previous valid value and timestamp on disk, but the affected listing is excluded from the current valuation. Failures report the final status, attempt count, and whether previous data was preserved or no previous value was available. An expired entry is retried on a later run; only a validated successful response replaces the old value and advances its timestamp.

Legacy app-only migration remains a separate opt-in command. To copy a cache to a separate destination and migrate only entries whose current validated listing metadata has exactly one unambiguous composite key, run:

```bash
python -m src.migrate_goo_cache \
  --source /path/to/old_goo_details.json \
  --destination /path/to/new_goo_details.json \
  --listing-details /path/to/validated_listing_details.json
```

The source must differ from the destination and is preserved. Explicit composite entries win over legacy candidates, conflicting candidates are reported and skipped, and ambiguous or invalid entries are never guessed. An existing destination is protected by atomic no-clobber publication unless `--overwrite` is explicitly supplied.

Atomic no-clobber publication requires hard-link support from the filesystem and mount driver. NTFS on Windows 10 and common Linux filesystems such as ext4, XFS, and Btrfs support it; FAT32/exFAT and some object-storage or WebDAV mounts do not. On unsupported targets, migration aborts with `OSError` and cleans up its temporary file rather than falling back to an unsafe overwrite. Routine migrations should use a destination outside tracked `data/`; the normal workflow never runs this command implicitly, and this PR does not modify tracked snapshots.

## Drop-rate estimates

For the gamble detector, we are interested in drop-rate estimates, when crafting badges, for items of Common rarity.

Based on the data so far (1025 crafted badges):
-   the drop-rates for Profile Backgrounds and for Emoticons are different (reject null hypothesis with 95% confidence),
-   conditionally to C/UC/R patterns, the drop-rates may be similar (fail to reject null hypothesis with 95% confidence).

where:
-   C/UC/R patterns are the numbers of Common/Uncommon/Rare items associated with each appID.

Therefore, we choose to estimate the drop-rates for Common rarity, conditionally to C/UC/R patterns.  
The values hard-coded in [`src/drop_rate_estimates.py`](src/drop_rate_estimates.py) are the centers of the [Wilson score intervals](https://en.wikipedia.org/wiki/Binomial_proportion_confidence_interval) with 95% confidence.

## Results

The [Wiki](https://github.com/woctezuma/steam-market/wiki) shows a ranking of packs with high buy orders.

Rankings are also available for gambles with items of "Common" rarity, obtained after crafting a badge:
-   [profile backgrounds](https://github.com/woctezuma/steam-market/wiki/Profile_backgrounds),
-   [emoticons](https://github.com/woctezuma/steam-market/wiki/Emoticons).

## References

-   [An example](https://www.resetera.com/threads/pc-gaming-era-april-2019-goodbye-uzzy-is-your-new-king.108742/page-123#post-20167882) of market arbitrage.
-   [A blog post about scraping Steam Market](https://www.blakeporterneuro.com/learning-python-project-3-scrapping-data-from-steams-community-market/)

<!-- Definitions -->

[sack-of-gems]: <https://steamcommunity.com/market/listings/753/753-Sack%20of%20Gems>

[build]: <https://github.com/woctezuma/steam-market/actions>
[build-image]: <https://github.com/woctezuma/steam-market/workflows/Python application/badge.svg?branch=master>

[pyup]: <https://pyup.io/repos/github/woctezuma/steam-market/>
[dependency-image]: <https://pyup.io/repos/github/woctezuma/steam-market/shield.svg>
[python3-image]: <https://pyup.io/repos/github/woctezuma/steam-market/python-3-shield.svg>

[codecov]: <https://codecov.io/gh/woctezuma/steam-market>
[codecov-image]: <https://codecov.io/gh/woctezuma/steam-market/branch/master/graph/badge.svg>

[codacy]: <https://app.codacy.com/gh/woctezuma/steam-market>
[codacy-image]: <https://api.codacy.com/project/badge/Grade/c1b2f9f7a02a47a4baa22f6439be9c8a>

