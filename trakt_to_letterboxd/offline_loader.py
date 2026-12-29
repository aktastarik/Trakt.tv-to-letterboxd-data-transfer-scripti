"""Offline loader for Trakt GDPR account data exports (ZIP, directory, or JSON)."""

from __future__ import annotations

import json
import logging
import zipfile
from pathlib import Path
from typing import Any, Mapping

from .models import CustomList, ExportBundle, Movie, RatingEntry, WatchEntry, WatchlistEntry

logger = logging.getLogger(__name__)


def _is_movie_record(item: Mapping[str, Any]) -> bool:
    item_type = str(item.get("type") or "").strip().lower()
    if item_type and item_type != "movie":
        return False
    if "episode" in item or "show" in item:
        return "movie" in item and item_type in ("", "movie")
    return isinstance(item.get("movie"), Mapping)


def _parse_history_items(records: list[Any]) -> list[WatchEntry]:
    entries: list[WatchEntry] = []
    for item in records:
        if not isinstance(item, Mapping) or not _is_movie_record(item):
            continue
        movie = Movie.from_trakt_movie(item.get("movie"))
        if movie is None:
            continue
        watched_at = item.get("watched_at") or item.get("last_watched_at")
        raw_id = item.get("id")
        entry_id = int(raw_id) if isinstance(raw_id, int) else None
        entries.append(
            WatchEntry(
                movie=movie,
                watched_at=str(watched_at) if watched_at else None,
                entry_id=entry_id,
                action=str(item.get("action")) if item.get("action") else None,
            )
        )
    return entries


def _parse_rating_items(records: list[Any]) -> list[RatingEntry]:
    entries: list[RatingEntry] = []
    for item in records:
        if not isinstance(item, Mapping) or not _is_movie_record(item):
            continue
        movie = Movie.from_trakt_movie(item.get("movie"))
        rating = item.get("rating")
        if movie is None or not isinstance(rating, (int, float)):
            continue
        int_rating = int(round(rating))
        if 1 <= int_rating <= 10:
            entries.append(
                RatingEntry(
                    movie=movie,
                    rating=int_rating,
                    rated_at=str(item.get("rated_at")) if item.get("rated_at") else None,
                )
            )
    return entries


def _parse_watchlist_items(records: list[Any]) -> list[WatchlistEntry]:
    entries: list[WatchlistEntry] = []
    for item in records:
        if not isinstance(item, Mapping) or not _is_movie_record(item):
            continue
        movie = Movie.from_trakt_movie(item.get("movie"))
        if movie is None:
            continue
        entries.append(
            WatchlistEntry(
                movie=movie,
                listed_at=str(item.get("listed_at")) if item.get("listed_at") else None,
                notes=str(item.get("notes")) if item.get("notes") else None,
            )
        )
    return entries


def _parse_lists_payload(records: list[Any], fallback_slug: str = "custom-list") -> list[CustomList]:
    """Parse Trakt custom list payloads in both nested and flat list-item shapes."""
    lists: list[CustomList] = []

    # Case 1: Array of list wrappers: [{"list": {...}, "items": [...]}]
    # or [{"name": ..., "ids": {"slug": ...}, "items": [...]}]
    wrapper_detected = False
    for entry in records:
        if not isinstance(entry, Mapping):
            continue
        if isinstance(entry.get("items"), list):
            wrapper_detected = True
            meta = entry.get("list") if isinstance(entry.get("list"), Mapping) else entry
            ids = meta.get("ids") if isinstance(meta.get("ids"), Mapping) else {}
            name = str(meta.get("name") or ids.get("slug") or fallback_slug).strip()
            slug = str(ids.get("slug") or name or fallback_slug).strip()
            description = str(meta.get("description") or "")
            items = _parse_watchlist_items(entry["items"])
            if items:
                lists.append(
                    CustomList(name=name, slug=slug, description=description, items=items)
                )

    if wrapper_detected:
        return lists

    # Case 2: Flat array of list items in a single list file (e.g., list-favorites.json)
    flat_items = _parse_watchlist_items(records)
    if flat_items:
        lists.append(CustomList(name=fallback_slug, slug=fallback_slug, items=flat_items))
    return lists


def _collect_json_files(path: Path) -> list[tuple[str, Any]]:
    """Read all JSON documents from a ZIP file, directory, or single JSON file."""
    if not path.exists():
        raise FileNotFoundError(f"Offline export path does not exist: {path}")

    documents: list[tuple[str, Any]] = []

    if path.is_file() and path.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(path, "r") as zf:
                for info in sorted(zf.infolist(), key=lambda i: i.filename):
                    if info.is_dir() or not info.filename.lower().endswith(".json"):
                        continue
                    try:
                        raw = zf.read(info.filename).decode("utf-8-sig")
                        documents.append((info.filename, json.loads(raw)))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        logger.warning("Skipping unreadable JSON '%s' in ZIP: %s", info.filename, exc)
        except zipfile.BadZipFile as exc:
            raise ValueError(f"Invalid ZIP archive: {path}") from exc
        return documents

    if path.is_dir():
        for json_file in sorted(path.rglob("*.json")):
            rel_name = json_file.relative_to(path).as_posix()
            try:
                raw = json_file.read_text(encoding="utf-8-sig")
                documents.append((rel_name, json.loads(raw)))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                logger.warning("Skipping unreadable JSON '%s': %s", rel_name, exc)
        return documents

    if path.is_file() and path.suffix.lower() == ".json":
        try:
            raw = path.read_text(encoding="utf-8-sig")
            documents.append((path.name, json.loads(raw)))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not parse JSON file {path}: {exc}") from exc
        return documents

    raise ValueError(
        f"Unsupported offline export format '{path}'. "
        "Provide a Trakt .zip archive, extracted directory, or .json file."
    )


def _ingest_combined_dict(
    payload: Mapping[str, Any],
    *,
    history_watches: list[WatchEntry],
    summary_watches: list[WatchEntry],
    ratings: list[RatingEntry],
    watchlist: list[WatchlistEntry],
    lists: list[CustomList],
    include_watchlist: bool,
    include_lists: bool,
) -> bool:
    matched = False
    if isinstance(payload.get("history"), list):
        history_watches.extend(_parse_history_items(payload["history"]))
        matched = True
    if isinstance(payload.get("watched"), list):
        summary_watches.extend(_parse_history_items(payload["watched"]))
        matched = True
    if isinstance(payload.get("watched_movies"), list):
        summary_watches.extend(_parse_history_items(payload["watched_movies"]))
        matched = True
    if isinstance(payload.get("ratings"), list):
        ratings.extend(_parse_rating_items(payload["ratings"]))
        matched = True
    if include_watchlist and isinstance(payload.get("watchlist"), list):
        watchlist.extend(_parse_watchlist_items(payload["watchlist"]))
        matched = True
    if include_lists and isinstance(payload.get("lists"), list):
        lists.extend(_parse_lists_payload(payload["lists"]))
        matched = True
    return matched


def load_offline_export(
    path: Path,
    *,
    include_watchlist: bool = True,
    include_lists: bool = True,
) -> ExportBundle:
    """Load Trakt movie data from a GDPR ZIP archive, directory, or JSON file."""
    documents = _collect_json_files(path)
    if not documents:
        raise ValueError(f"No JSON files found in '{path}'.")

    history_watches: list[WatchEntry] = []
    summary_watches: list[WatchEntry] = []
    ratings: list[RatingEntry] = []
    watchlist: list[WatchlistEntry] = []
    lists: list[CustomList] = []
    recognized_files = 0

    for rel_name, data in documents:
        lower_path = rel_name.replace("\\", "/").lower()
        stem = Path(rel_name).stem.lower()

        if isinstance(data, Mapping):
            if _ingest_combined_dict(
                data,
                history_watches=history_watches,
                summary_watches=summary_watches,
                ratings=ratings,
                watchlist=watchlist,
                lists=lists,
                include_watchlist=include_watchlist,
                include_lists=include_lists,
            ):
                recognized_files += 1
            continue

        if not isinstance(data, list):
            continue

        # Skip explicitly non-movie Trakt GDPR files (shows, episodes, seasons, comments, etc.)
        if any(
            token in stem
            for token in ("shows", "episodes", "seasons", "comments", "likes", "profile", "settings")
        ) and "movies" not in stem and not stem.startswith("history") and not stem.startswith("watchlist") and not stem.startswith("list"):
            continue

        if stem.startswith("history"):
            history_watches.extend(_parse_history_items(data))
            recognized_files += 1
        elif stem.startswith("watched"):
            summary_watches.extend(_parse_history_items(data))
            recognized_files += 1
        elif stem.startswith("rating"):
            ratings.extend(_parse_rating_items(data))
            recognized_files += 1
        elif stem.startswith("watchlist"):
            if include_watchlist:
                watchlist.extend(_parse_watchlist_items(data))
            recognized_files += 1
        elif stem.startswith("list") or "/lists/" in f"/{lower_path}":
            if include_lists:
                fallback = stem
                for prefix in ("list-", "list_", "lists-", "lists_"):
                    if fallback.startswith(prefix):
                        fallback = fallback[len(prefix) :]
                        break
                lists.extend(_parse_lists_payload(data, fallback_slug=fallback or "custom-list"))
            recognized_files += 1

    if recognized_files == 0:
        raise ValueError(
            f"No recognizable Trakt export JSON files found in '{path}'. "
            "Expected files such as history-*.json, watched-movies.json, "
            "ratings-movies.json, watchlist.json, or lists.json."
        )

    # Combine detailed history with summary watched-movies (avoiding duplicates of movies
    # already represented in detailed history).
    history_keys = {entry.movie.canonical_key() for entry in history_watches}
    combined_watches = list(history_watches)
    for entry in summary_watches:
        if entry.movie.canonical_key() not in history_keys:
            combined_watches.append(entry)

    return ExportBundle(
        watches=combined_watches,
        ratings=ratings,
        watchlist=watchlist,
        lists=lists,
        source=f"offline-export:{path}",
    )
