# 🎬 Trakt.tv → Letterboxd

Prepare local CSV files from your Trakt movie history, ratings, watchlist and custom lists, then upload them to Letterboxd yourself.

> [!IMPORTANT]
> **Experimental Python prototype**
>
> The script reads only the first page of each API response. Exports can be incomplete. For repeat viewings, it keeps the last entry processed for each IMDb ID, which may be an older viewing.

## What gets exported?

| Content | CSV file | Details |
| --- | --- | --- |
| Film diary | `letterboxd_watched_films_diary.csv` | Each row pairs a viewing date with a rating when available. |
| Watchlist | `letterboxd_watchlist.csv` | Includes title, year, IMDb ID and TMDb ID. |
| Custom lists | `letterboxd_list_<list_slug>.csv` | One file per nonempty movie list. The script replaces nonalphanumeric characters in the list slug with underscores. |

The script skips TV shows and movies without IMDb IDs. Future plans include pagination, separate diary entries for repeat viewings and automatic token renewal.

## Sample diary entry

A Trakt rating of **9/10** for *The Matrix* becomes **4.5/5**. The script divides the score by two and leaves `Review` blank.

```csv
Title,Year,WatchedDate,Rating,imdbID,tmdbID,Review
The Matrix,1999,2023-05-15,4.5,tt0133093,603,
```

## Quick start

Install Git and a recent version of Python 3. Run these commands in a private folder outside cloud sync. The only external Python dependency is `requests`.

> [!WARNING]
> The script stores your client secret and tokens in **plain text** in `trakt_config.json` in the working directory. Terminal input is visible. Keep your configuration, PIN, terminal output and CSV files private.

### 1. Set up the environment

```sh
git clone https://github.com/aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti.git trakt-csv
mkdir trakt-data
cd trakt-data
```

**macOS / Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r ../trakt-csv/requirements.txt
```

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r ../trakt-csv/requirements.txt
```

### 2. Connect to Trakt

1. Register your app on the [Trakt applications page](https://trakt.tv/oauth/applications). Use the script's redirect URI, `urn:ietf:wg:oauth:2.0:oob`.
2. From the same terminal in `trakt-data`, run

   ```sh
   python ../trakt-csv/trakt_to_letterboxd_migrator.py
   ```

3. Enter your client ID and client secret on the first run. When prompted for a PIN, click **Authorize** next to your app on Trakt and enter the PIN in the terminal. Repeat this PIN step on each run.

### 3. Check your CSV files

Look in `trakt-data`. Move previous exports elsewhere before running the script again. It overwrites files with matching names and skips empty results, so an old file may remain.

Back up your Letterboxd data. Try importing a copy of the diary with just a few rows. Check movie matches, dates and ratings before confirming. Upload your watchlist and each custom list separately to the corresponding list.

## Troubleshooting

- **PIN rejected?** Check your app credentials and redirect URI, then request a new PIN.
- **Missing file?** Look for API errors in the terminal. If you hit a rate limit, wait before retrying.
- **Reporting a bug?** Include your Python version, operating system and error message after removing credentials and personal information.

## Star History

[Open Star History](https://www.star-history.com/#aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti&Date) · The chart may be empty until the first star.

[![Trakt.tv → Letterboxd GitHub star history](https://api.star-history.com/svg?repos=aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti&type=Date)](https://www.star-history.com/#aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti&Date)
