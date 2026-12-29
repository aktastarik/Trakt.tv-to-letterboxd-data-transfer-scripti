# Trakt.tv to Letterboxd Migrator

Export your Trakt.tv movie watch history, ratings, watchlist, and custom lists into clean, Letterboxd-ready UTF-8 CSV files — either directly from the **Trakt API v2** (public profiles or OAuth Device Flow for private accounts) or completely offline from a **Trakt GDPR data export (`.zip` / JSON)**.

## Features

- **Full Trakt API v2 support:** Required v2 headers (`trakt-api-version: 2`, `trakt-api-key`, descriptive `User-Agent`), complete pagination (`X-Pagination-Page-Count`), automatic exponential backoff on HTTP `429` (`Retry-After`) and transient `5xx` errors, and clear error hints for private profiles (`401`/`403`).
- **Two authentication modes — or none at all:**
  - **Offline GDPR export (`--from-export`):** Convert a Trakt account export `.zip` / folder / `.json` with zero API keys.
  - **Public profile (`--username` + `--client-id`):** Export any public Trakt profile using only a Client ID.
  - **OAuth 2.0 Device Flow (`--auth`):** Sign in cleanly in the browser for private profiles (`me`), higher rate limits, and optional cached token reuse + automatic refresh (`--token-file`).
- **Accurate Letterboxd CSV formatting:**
  - Chronological watch history with **rewatch detection** (`Rewatch=true` on 2nd+ viewings) and exact duplicate watch deduplication.
  - Exact ID preservation (`tmdbID` and `imdbID`, never dropping films that only have a TMDb ID).
  - Native `Rating10` (`1`–`10`) mapping, `WatchedDate` in `YYYY-MM-DD` (with optional `--timezone`), UTF-8 escaping, and automatic splitting before Letterboxd's **1 MB** upload limit (or custom `--split-limit`).
- **Safe by default:** Zero hardcoded secrets, `.env` / environment variable support, and `--dry-run` preview mode.

## Output Files

| File | Letterboxd columns | Where to upload on Letterboxd |
| --- | --- | --- |
| `letterboxd-diary.csv` | `tmdbID, imdbID, Title, Year, Rating10, WatchedDate, Rewatch, Tags, Review` | [Settings → Import & Export → Import your data](https://letterboxd.com/import/) |
| `letterboxd-ratings.csv` | `tmdbID, imdbID, Title, Year, Rating10` | [Import your data](https://letterboxd.com/import/) (useful if you rated movies without watch dates) |
| `letterboxd-watched.csv` | `tmdbID, imdbID, Title, Year, Rating10` | Generated only if an offline export has undated watched movies |
| `letterboxd-watchlist.csv` | `tmdbID, imdbID, Title, Year` | [Watchlist](https://letterboxd.com/watchlist/) → **Import films to watchlist** |
| `lists/<slug>.csv` | `tmdbID, imdbID, Title, Year` | Create/edit a list on Letterboxd → **Import** |

> [!TIP]
> Letterboxd enforces a **1 MB** maximum CSV upload size. Any file exceeding 950 KB (or your `--split-limit` row count) is automatically split into `-part1.csv`, `-part2.csv`, etc. with headers repeated in each file.

## Installation

Requires **Python 3.10+**. The only runtime dependency is `requests`.

```sh
git clone https://github.com/aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti.git
cd Trakt.tv-to-letterboxd-data-transfer-scripti
python -m venv .venv
```

Activate the virtual environment and install:

- **macOS / Linux:** `source .venv/bin/activate && pip install -e .`
- **Windows PowerShell:** `.\.venv\Scripts\Activate.ps1; pip install -e .`

You can run the tool as `trakt-to-letterboxd`, `python -m trakt_to_letterboxd`, or `python trakt_to_letterboxd_migrator.py`.

## Usage

### Option 1: Offline Trakt GDPR Export (No API App Needed)

1. Go to [trakt.tv/settings/data](https://trakt.tv/settings/data) and request a **Raw Export** `.zip` archive.
2. Convert the downloaded `.zip` (or an extracted folder / `.json` file):

```sh
trakt-to-letterboxd --from-export ~/Downloads/trakt-backup.zip --output-dir ./letterboxd-export
```

### Option 2: Public Trakt Profile (API Client ID Only)

1. Create a free app at [trakt.tv/oauth/applications](https://trakt.tv/oauth/applications) (redirect URI: `urn:ietf:wg:oauth:2.0:oob`) and copy the **Client ID**.
2. Set `TRAKT_CLIENT_ID` (or copy `.env.example` to `.env`, which is gitignored) and run:

```sh
trakt-to-letterboxd --username YOUR_TRAKT_USERNAME --output-dir ./letterboxd-export
```

### Option 3: Private Trakt Account (OAuth 2.0 Device Flow)

Provide both `TRAKT_CLIENT_ID` and `TRAKT_CLIENT_SECRET` (via `.env`, environment variables, or CLI flags) and pass `--auth`:

```sh
trakt-to-letterboxd --auth --output-dir ./letterboxd-export
```

The CLI prints a short activation URL and code (e.g. `https://trakt.tv/activate`). Approve it in your browser and the export starts automatically. Add `--token-file ~/.config/trakt-to-letterboxd/token.json` if you want to reuse and automatically refresh your token across runs (the client secret is never written to the token file).

### Useful CLI Options

```sh
# Preview files and row counts without writing anything to disk
trakt-to-letterboxd --from-export trakt-backup.zip --dry-run

# Skip watchlist or custom lists
trakt-to-letterboxd --username alice --no-include-watchlist --no-include-lists

# Split CSVs at 1,900 rows and format WatchedDate in a specific timezone
trakt-to-letterboxd --auth --split-limit 1900 --timezone Europe/Istanbul
```

Run `trakt-to-letterboxd --help` to see all options.

## Uploading to Letterboxd

1. Back up your existing Letterboxd data first ([Settings → Import & Export](https://letterboxd.com/settings/data/)).
2. Open [letterboxd.com/import](https://letterboxd.com/import/) and upload `letterboxd-diary.csv` (or its `-part*.csv` chunks in order). Review matched films, dates, rewatches, and ratings before confirming.
3. If the export summary notes rated movies without watch dates, also upload `letterboxd-ratings.csv` on the same import page (and `letterboxd-watched.csv` if generated).
4. Open your [Letterboxd Watchlist](https://letterboxd.com/watchlist/) and upload `letterboxd-watchlist.csv`.
5. For each file in `lists/<slug>.csv`, create or edit a list on Letterboxd and import that CSV.

## Troubleshooting

- **HTTP 401 / 403 on a username:** The Trakt profile is likely private (re-run with `--auth`) or your `TRAKT_CLIENT_ID` is invalid.
- **HTTP 429 rate limit:** The client automatically respects `Retry-After` and retries with exponential backoff. If you have a massive library and exhaust retries, wait a few minutes and re-run (or use `--from-export`).
- **Windows timezone error:** For non-UTC `--timezone` names on Windows, install `pip install tzdata`.

## Development & Tests

```sh
pip install -e ".[dev]"
pytest -v
```

## Star History

[Open Star History](https://www.star-history.com/#aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti&Date)

[![Trakt.tv → Letterboxd GitHub star history](https://api.star-history.com/svg?repos=aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti&type=Date)](https://www.star-history.com/#aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti&Date)
