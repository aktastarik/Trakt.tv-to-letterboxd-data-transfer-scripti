"""Convert Trakt movie data into Letterboxd-compatible CSV row structures."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import ExportBundle, Movie, RatingEntry, WatchEntry

DIARY_COLUMNS: tuple[str, ...] = (
    "tmdbID",
    "imdbID",
    "Title",
    "Year",
    "Rating10",
    "WatchedDate",
    "Rewatch",
    "Tags",
    "Review",
)

RATINGS_COLUMNS: tuple[str, ...] = (
    "tmdbID",
    "imdbID",
    "Title",
    "Year",
    "Rating10",
)

WATCHED_COLUMNS: tuple[str, ...] = (
    "tmdbID",
    "imdbID",
    "Title",
    "Year",
    "Rating10",
)

WATCHLIST_COLUMNS: tuple[str, ...] = (
    "tmdbID",
    "imdbID",
    "Title",
    "Year",
)

LIST_COLUMNS: tuple[str, ...] = (
    "tmdbID",
    "imdbID",
    "Title",
    "Year",
)


@dataclass
class ConvertedExport:
    """Letterboxd CSV-ready row datasets plus conversion diagnostics."""

    diary_rows: list[dict[str, str]] = field(default_factory=list)
    ratings_rows: list[dict[str, str]] = field(default_factory=list)
    watched_rows: list[dict[str, str]] = field(default_factory=list)
    watchlist_rows: list[dict[str, str]] = field(default_factory=list)
    list_rows: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    list_titles: dict[str, str] = field(default_factory=dict)
    rewatch_count: int = 0
    unlogged_rated_count: int = 0
    duplicate_watches_skipped: int = 0


def resolve_timezone(tz_name: str = "UTC") -> tzinfo:
    """Resolve an IANA timezone name (handling UTC natively on all platforms)."""
    cleaned = tz_name.strip()
    if not cleaned or cleaned.upper() in ("UTC", "Z", "GMT"):
        return timezone.utc
    try:
        return ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(
            f"Unknown timezone '{tz_name}'. Use 'UTC' or a valid IANA name like "
            "'America/New_York' or 'Europe/Istanbul' (on Windows, install the 'tzdata' package)."
        ) from exc


def parse_trakt_timestamp(timestamp: str | None, tz: tzinfo = timezone.utc) -> datetime | None:
    """Parse an ISO-8601 Trakt timestamp and convert it to the target timezone."""
    if not timestamp:
        return None
    text = timestamp.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz)


def format_watched_date(timestamp: str | None, tz: tzinfo = timezone.utc) -> str:
    """Format a Trakt timestamp as Letterboxd's required YYYY-MM-DD date string."""
    dt = parse_trakt_timestamp(timestamp, tz=tz)
    return dt.strftime("%Y-%m-%d") if dt is not None else ""


def normalize_rating10(rating: int | float | None) -> str:
    """Validate and format a Trakt 1-10 rating for Letterboxd's Rating10 column."""
    if rating is None or isinstance(rating, bool):
        return ""
    int_val = int(round(rating))
    if 1 <= int_val <= 10:
        return str(int_val)
    return ""


def _movie_base_fields(movie: Movie) -> dict[str, str]:
    return {
        "tmdbID": str(movie.tmdb_id) if movie.tmdb_id is not None else "",
        "imdbID": movie.imdb_id or "",
        "Title": movie.title,
        "Year": str(movie.year) if movie.year is not None else "",
    }


def _deduplicate_ratings(ratings: list[RatingEntry], tz: tzinfo) -> dict[str, RatingEntry]:
    """Keep the most recent valid 1-10 rating per canonical movie key."""
    best: dict[str, tuple[datetime, RatingEntry]] = {}
    epoch = datetime.min.replace(tzinfo=timezone.utc)

    for entry in ratings:
        if not entry.movie.has_usable_identifier():
            continue
        if not normalize_rating10(entry.rating):
            continue
        key = entry.movie.canonical_key()
        rated_dt = parse_trakt_timestamp(entry.rated_at, tz=tz) or epoch
        prev = best.get(key)
        if prev is None:
            best[key] = (rated_dt, entry)
        else:
            prev_dt, prev_entry = prev
            merged_movie = entry.movie.merge_missing(prev_entry.movie)
            if rated_dt >= prev_dt:
                best[key] = (
                    rated_dt,
                    RatingEntry(movie=merged_movie, rating=entry.rating, rated_at=entry.rated_at),
                )
            else:
                best[key] = (
                    prev_dt,
                    RatingEntry(
                        movie=prev_entry.movie.merge_missing(entry.movie),
                        rating=prev_entry.rating,
                        rated_at=prev_entry.rated_at,
                    ),
                )

    return {key: pair[1] for key, pair in best.items()}


def convert_bundle(bundle: ExportBundle, *, tz_name: str = "UTC") -> ConvertedExport:
    """Transform a Trakt ExportBundle into Letterboxd CSV row collections."""
    tz = resolve_timezone(tz_name)
    result = ConvertedExport()

    # 1. Deduplicate ratings first so metadata (e.g., tmdbID/imdbID) can enrich movies.
    ratings_by_key = _deduplicate_ratings(bundle.ratings, tz=tz)

    # 2. Separate dated watch history from undated watched records and deduplicate exact events.
    dated_watches: list[tuple[datetime, int, WatchEntry]] = []
    undated_watches: dict[str, WatchEntry] = {}
    seen_event_signatures: set[tuple[str, str]] = set()

    for idx, entry in enumerate(bundle.watches):
        if not entry.movie.has_usable_identifier():
            continue
        key = entry.movie.canonical_key()
        dt = parse_trakt_timestamp(entry.watched_at, tz=tz)
        if dt is None:
            if key not in undated_watches:
                undated_watches[key] = entry
            continue

        if entry.entry_id is not None:
            sig = (key, f"id:{entry.entry_id}")
        else:
            sig = (key, f"ts:{dt.astimezone(timezone.utc).isoformat()}")

        if sig in seen_event_signatures:
            result.duplicate_watches_skipped += 1
            continue
        seen_event_signatures.add(sig)
        dated_watches.append((dt, idx, entry))

    # 3. Sort chronologically (oldest first) so Rewatch=true marks 2nd+ viewings accurately.
    dated_watches.sort(
        key=lambda item: (
            item[0],
            item[2].entry_id if item[2].entry_id is not None else item[1],
            item[2].movie.title.casefold(),
        )
    )

    # Identify the latest diary index per movie so Rating10 is attached to the most recent viewing.
    latest_diary_idx_by_key: dict[str, int] = {}
    for pos, (_, _, entry) in enumerate(dated_watches):
        latest_diary_idx_by_key[entry.movie.canonical_key()] = pos

    seen_movies: set[str] = set()
    for pos, (dt, _, entry) in enumerate(dated_watches):
        key = entry.movie.canonical_key()
        movie = entry.movie
        rating_entry = ratings_by_key.get(key)
        if rating_entry is not None:
            movie = movie.merge_missing(rating_entry.movie)

        is_rewatch = key in seen_movies
        seen_movies.add(key)
        if is_rewatch:
            result.rewatch_count += 1

        rating10 = ""
        if rating_entry is not None and latest_diary_idx_by_key.get(key) == pos:
            rating10 = normalize_rating10(rating_entry.rating)

        row = _movie_base_fields(movie)
        row["Rating10"] = rating10
        row["WatchedDate"] = dt.strftime("%Y-%m-%d")
        row["Rewatch"] = "true" if is_rewatch else ""
        row["Tags"] = ""
        row["Review"] = ""
        result.diary_rows.append(row)

    # 4. Undated watched movies (only if not already present in dated diary).
    for key, entry in undated_watches.items():
        if key in seen_movies:
            continue
        movie = entry.movie
        rating_entry = ratings_by_key.get(key)
        if rating_entry is not None:
            movie = movie.merge_missing(rating_entry.movie)
        row = _movie_base_fields(movie)
        row["Rating10"] = normalize_rating10(rating_entry.rating) if rating_entry else ""
        result.watched_rows.append(row)

    # 5. Ratings table (all rated movies, sorted deterministically).
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    sorted_ratings = sorted(
        ratings_by_key.items(),
        key=lambda kv: (
            parse_trakt_timestamp(kv[1].rated_at, tz=tz) or epoch,
            kv[1].movie.title.casefold(),
        ),
    )
    for key, rating_entry in sorted_ratings:
        if key not in seen_movies:
            result.unlogged_rated_count += 1
        row = _movie_base_fields(rating_entry.movie)
        row["Rating10"] = normalize_rating10(rating_entry.rating)
        result.ratings_rows.append(row)

    # 6. Watchlist (deduplicated, preserving Trakt order).
    seen_watchlist: set[str] = set()
    for wl_entry in bundle.watchlist:
        if not wl_entry.movie.has_usable_identifier():
            continue
        key = wl_entry.movie.canonical_key()
        if key in seen_watchlist:
            continue
        seen_watchlist.add(key)
        result.watchlist_rows.append(_movie_base_fields(wl_entry.movie))

    # 7. Custom lists (deduplicated per list, preserving order).
    for custom_list in bundle.lists:
        seen_in_list: set[str] = set()
        rows: list[dict[str, str]] = []
        for item in custom_list.items:
            if not item.movie.has_usable_identifier():
                continue
            key = item.movie.canonical_key()
            if key in seen_in_list:
                continue
            seen_in_list.add(key)
            rows.append(_movie_base_fields(item.movie))
        if rows:
            slug_key = custom_list.slug or custom_list.name or "custom-list"
            if slug_key in result.list_rows:
                # Merge items cleanly if the same list slug appeared across multiple files.
                existing_keys = {
                    (r["tmdbID"], r["imdbID"], r["Title"], r["Year"])
                    for r in result.list_rows[slug_key]
                }
                for row in rows:
                    row_sig = (row["tmdbID"], row["imdbID"], row["Title"], row["Year"])
                    if row_sig not in existing_keys:
                        result.list_rows[slug_key].append(row)
                        existing_keys.add(row_sig)
            else:
                result.list_rows[slug_key] = rows
                result.list_titles[slug_key] = custom_list.name or slug_key

    return result
