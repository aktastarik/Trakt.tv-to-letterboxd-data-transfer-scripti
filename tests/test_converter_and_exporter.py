"""Tests for Letterboxd conversion (rewatches, dates, Rating10, IDs) and CSV export."""

from __future__ import annotations

import csv
from datetime import timedelta, timezone
from pathlib import Path

import pytest

from trakt_to_letterboxd.converter import (
    DIARY_COLUMNS,
    LIST_COLUMNS,
    RATINGS_COLUMNS,
    WATCHLIST_COLUMNS,
    convert_bundle,
    format_watched_date,
    normalize_rating10,
    resolve_timezone,
)
from trakt_to_letterboxd.exporter import sanitize_slug, write_letterboxd_csvs
from trakt_to_letterboxd.models import (
    CustomList,
    ExportBundle,
    Movie,
    RatingEntry,
    WatchEntry,
    WatchlistEntry,
)


def test_rewatch_detection_chronological_order_and_rating10_attachment() -> None:
    matrix = Movie(title="The Matrix", year=1999, imdb_id="tt0133093", tmdb_id=603)
    parasite = Movie(title="Parasite", year=2019, imdb_id=None, tmdb_id=496243)
    unlogged_rated = Movie(title="Spirited Away", year=2001, imdb_id="tt0245429", tmdb_id=129)

    # Deliberately supply watches newest-first (as Trakt API returns) plus a duplicate entry_id.
    bundle = ExportBundle(
        watches=[
            WatchEntry(movie=matrix, watched_at="2025-06-10T21:00:00.000Z", entry_id=300),
            WatchEntry(movie=matrix, watched_at="2025-06-10T21:00:00.000Z", entry_id=300),  # dup
            WatchEntry(movie=parasite, watched_at="2024-03-15T19:30:00.000Z", entry_id=200),
            WatchEntry(movie=matrix, watched_at="2022-01-05T14:00:00.000Z", entry_id=100),
            WatchEntry(movie=matrix, watched_at="2024-08-20T18:00:00.000Z", entry_id=250),
        ],
        ratings=[
            RatingEntry(movie=matrix, rating=9, rated_at="2025-06-10T23:00:00.000Z"),
            RatingEntry(movie=parasite, rating=10, rated_at="2024-03-16T00:00:00.000Z"),
            RatingEntry(movie=unlogged_rated, rating=8, rated_at="2023-05-01T00:00:00.000Z"),
        ],
    )

    converted = convert_bundle(bundle)

    assert converted.duplicate_watches_skipped == 1
    assert converted.rewatch_count == 2
    assert converted.unlogged_rated_count == 1
    assert len(converted.diary_rows) == 4

    # Chronological order: Matrix (2022), Parasite (2024-03), Matrix (2024-08), Matrix (2025-06)
    assert [r["WatchedDate"] for r in converted.diary_rows] == [
        "2022-01-05",
        "2024-03-15",
        "2024-08-20",
        "2025-06-10",
    ]
    assert [r["Rewatch"] for r in converted.diary_rows] == ["", "", "true", "true"]
    # Rating10 attaches to the latest watch of Matrix (index 3) and single watch of Parasite (index 1).
    assert [r["Rating10"] for r in converted.diary_rows] == ["", "10", "", "9"]
    # Parasite has no imdbID but keeps tmdbID.
    assert converted.diary_rows[1]["tmdbID"] == "496243"
    assert converted.diary_rows[1]["imdbID"] == ""

    # All 3 rated films appear in ratings_rows (including unlogged Spirited Away).
    assert len(converted.ratings_rows) == 3
    assert {r["Title"]: r["Rating10"] for r in converted.ratings_rows} == {
        "The Matrix": "9",
        "Parasite": "10",
        "Spirited Away": "8",
    }


def test_timestamp_timezone_formatting_and_rating10_validation() -> None:
    utc_ts = "2025-05-02T01:30:00.000Z"
    assert format_watched_date(utc_ts, timezone.utc) == "2025-05-02"
    assert format_watched_date(utc_ts, timezone(timedelta(hours=-5))) == "2025-05-01"
    assert format_watched_date("not-a-date", timezone.utc) == ""

    assert normalize_rating10(1) == "1"
    assert normalize_rating10(10) == "10"
    assert normalize_rating10(0) == ""
    assert normalize_rating10(11) == ""
    assert normalize_rating10(None) == ""

    assert resolve_timezone("UTC") is timezone.utc
    with pytest.raises(ValueError, match="Unknown timezone"):
        resolve_timezone("Mars/Olympus_Mons")


def test_csv_export_utf8_escaping_lists_and_splitting(tmp_path: Path) -> None:
    movies = [
        Movie(title='Amélie, "Le Fabuleux Destin"', year=2001, imdb_id="tt0211915", tmdb_id=194),
        Movie(title="Kış Uykusu", year=2014, imdb_id="tt2758880", tmdb_id=265177),
        Movie(title="千と千尋の神隠し", year=2001, imdb_id="tt0245429", tmdb_id=129),
    ]
    bundle = ExportBundle(
        watches=[
            WatchEntry(movie=movies[0], watched_at="2024-01-01T12:00:00Z", entry_id=1),
            WatchEntry(movie=movies[1], watched_at="2024-01-02T12:00:00Z", entry_id=2),
            WatchEntry(movie=movies[2], watched_at="2024-01-03T12:00:00Z", entry_id=3),
        ],
        ratings=[
            RatingEntry(movie=movies[0], rating=9),
            RatingEntry(movie=movies[1], rating=10),
        ],
        watchlist=[
            WatchlistEntry(movie=movies[2]),
            WatchlistEntry(movie=movies[2]),  # duplicate should be deduplicated
        ],
        lists=[
            CustomList(
                name="World Cinema",
                slug="../World Cinema!!",
                items=[WatchlistEntry(movie=movies[0]), WatchlistEntry(movie=movies[1])],
            ),
            CustomList(
                name="Reserved",
                slug="CON",
                items=[WatchlistEntry(movie=movies[2])],
            ),
        ],
    )

    converted = convert_bundle(bundle)
    report = write_letterboxd_csvs(converted, tmp_path, split_limit=2)

    # Diary has 3 rows with split_limit=2 -> part1 (2 rows) + part2 (1 row)
    part1 = tmp_path / "letterboxd-diary-part1.csv"
    part2 = tmp_path / "letterboxd-diary-part2.csv"
    assert part1.is_file()
    assert part2.is_file()

    with part1.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames or ()) == DIARY_COLUMNS
        rows_p1 = list(reader)
    assert len(rows_p1) == 2
    assert rows_p1[0]["Title"] == 'Amélie, "Le Fabuleux Destin"'
    assert rows_p1[1]["Title"] == "Kış Uykusu"

    with part2.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames or ()) == DIARY_COLUMNS
        rows_p2 = list(reader)
    assert len(rows_p2) == 1
    assert rows_p2[0]["Title"] == "千と千尋の神隠し"

    # Ratings & deduplicated watchlist
    with (tmp_path / "letterboxd-ratings.csv").open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames or ()) == RATINGS_COLUMNS
        assert len(list(reader)) == 2

    with (tmp_path / "letterboxd-watchlist.csv").open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames or ()) == WATCHLIST_COLUMNS
        assert len(list(reader)) == 1

    # Custom lists saved safely under lists/<sanitized-slug>.csv
    world_list = tmp_path / "lists" / "world-cinema.csv"
    reserved_list = tmp_path / "lists" / "con-list.csv"
    assert world_list.is_file()
    assert reserved_list.is_file()
    with world_list.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames or ()) == LIST_COLUMNS
        assert len(list(reader)) == 2

    assert report.dry_run is False
    assert all(item.written for item in report.files)


def test_dry_run_and_byte_size_splitting(tmp_path: Path) -> None:
    movies = [
        Movie(title=f"Long Title Movie {i:03d} " + ("X" * 60), year=2020, tmdb_id=1000 + i)
        for i in range(10)
    ]
    bundle = ExportBundle(
        watchlist=[WatchlistEntry(movie=m) for m in movies],
    )
    converted = convert_bundle(bundle)

    # Dry run writes nothing to disk.
    dry_report = write_letterboxd_csvs(converted, tmp_path / "dry", max_bytes=300, dry_run=True)
    assert not (tmp_path / "dry").exists()
    assert len(dry_report.files) > 1
    assert all(not item.written for item in dry_report.files)
    assert all(item.byte_size <= 300 for item in dry_report.files)
    assert dry_report.total_rows == 10

    assert sanitize_slug("///") == "list"
    assert sanitize_slug("NUL") == "nul-list"
