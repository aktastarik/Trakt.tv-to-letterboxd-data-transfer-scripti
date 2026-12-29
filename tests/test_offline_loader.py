"""Tests for offline Trakt GDPR export loader (ZIP, directory, and JSON)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from trakt_to_letterboxd.converter import convert_bundle
from trakt_to_letterboxd.offline_loader import load_offline_export


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def test_load_offline_gdpr_zip_archive(tmp_path: Path) -> None:
    zip_path = tmp_path / "trakt-backup-2026.zip"
    history_1 = [
        {
            "id": 1001,
            "watched_at": "2023-04-10T20:00:00.000Z",
            "action": "scrobble",
            "type": "movie",
            "movie": {
                "title": "Blade Runner 2049",
                "year": 2017,
                "ids": {"trakt": 216695, "imdb": "tt1856101", "tmdb": 335984},
            },
        },
        # TV episode inside history must be skipped
        {
            "id": 1002,
            "watched_at": "2023-04-11T20:00:00.000Z",
            "type": "episode",
            "show": {"title": "Andor", "year": 2022, "ids": {"imdb": "tt9253284"}},
            "episode": {"season": 1, "number": 1, "title": "Kassa"},
        },
    ]
    history_2 = [
        {
            "id": 1003,
            "watched_at": "2025-01-12T22:00:00.000Z",
            "action": "watch",
            "type": "movie",
            "movie": {
                "title": "Blade Runner 2049",
                "year": 2017,
                "ids": {"trakt": 216695, "imdb": "tt1856101", "tmdb": 335984},
            },
        }
    ]
    watched_movies = [
        # Already in history -> must NOT be duplicated
        {
            "plays": 2,
            "last_watched_at": "2025-01-12T22:00:00.000Z",
            "movie": {
                "title": "Blade Runner 2049",
                "year": 2017,
                "ids": {"imdb": "tt1856101", "tmdb": 335984},
            },
        },
        # Undated movie only in watched-movies -> should be preserved as undated watched
        {
            "plays": 1,
            "movie": {
                "title": "Oldboy",
                "year": 2003,
                "ids": {"imdb": "tt0364569", "tmdb": 670},
            },
        },
    ]
    ratings_movies = [
        {
            "rated_at": "2025-01-13T00:00:00.000Z",
            "rating": 10,
            "type": "movie",
            "movie": {
                "title": "Blade Runner 2049",
                "year": 2017,
                "ids": {"imdb": "tt1856101", "tmdb": 335984},
            },
        }
    ]
    watchlist = [
        {
            "listed_at": "2025-02-01T00:00:00.000Z",
            "type": "movie",
            "movie": {
                "title": "Past Lives",
                "year": 2023,
                "ids": {"imdb": "tt13238346", "tmdb": 666277},
            },
        },
        {
            "listed_at": "2025-02-01T00:00:00.000Z",
            "type": "show",
            "show": {"title": "Severance", "year": 2022},
        },
    ]
    lists = [
        {
            "list": {
                "name": "Neo-Noir Favorites",
                "description": "Rain and neon.",
                "ids": {"trakt": 999, "slug": "neo-noir-favorites"},
            },
            "items": [
                {
                    "rank": 1,
                    "type": "movie",
                    "movie": {
                        "title": "Drive",
                        "year": 2011,
                        "ids": {"imdb": "tt0780504", "tmdb": 64690},
                    },
                }
            ],
        }
    ]

    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("history-1.json", json.dumps(history_1))
        zf.writestr("history-2.json", json.dumps(history_2))
        zf.writestr("watched-movies.json", json.dumps(watched_movies))
        zf.writestr("ratings-movies.json", json.dumps(ratings_movies))
        zf.writestr("watchlist.json", json.dumps(watchlist))
        zf.writestr("lists.json", json.dumps(lists))
        zf.writestr("ratings-shows.json", json.dumps([{"rating": 9, "show": {"title": "Lost"}}]))

    bundle = load_offline_export(zip_path)
    converted = convert_bundle(bundle)

    assert len(converted.diary_rows) == 2
    assert converted.rewatch_count == 1
    assert converted.diary_rows[0]["Rewatch"] == ""
    assert converted.diary_rows[1]["Rewatch"] == "true"
    assert converted.diary_rows[1]["Rating10"] == "10"

    assert len(converted.watched_rows) == 1
    assert converted.watched_rows[0]["Title"] == "Oldboy"

    assert len(converted.watchlist_rows) == 1
    assert converted.watchlist_rows[0]["Title"] == "Past Lives"

    assert "neo-noir-favorites" in converted.list_rows
    assert converted.list_rows["neo-noir-favorites"][0]["Title"] == "Drive"


def test_load_offline_directory_and_combined_json(tmp_path: Path) -> None:
    export_dir = tmp_path / "extracted"
    _write_json(
        export_dir / "watched" / "history-1.json",
        [
            {
                "watched_at": "2024-07-04T18:00:00Z",
                "type": "movie",
                "movie": {"title": "Jaws", "year": 1975, "ids": {"imdb": "tt0073195", "tmdb": 578}},
            }
        ],
    )
    _write_json(
        export_dir / "lists" / "summer-classics.json",
        [
            {
                "type": "movie",
                "movie": {"title": "Jaws", "year": 1975, "ids": {"imdb": "tt0073195", "tmdb": 578}},
            }
        ],
    )

    bundle = load_offline_export(export_dir)
    assert len(bundle.watches) == 1
    assert len(bundle.lists) == 1
    assert bundle.lists[0].slug == "summer-classics"

    combined_path = tmp_path / "combined.json"
    _write_json(
        combined_path,
        {
            "history": [
                {
                    "watched_at": "2024-05-01T12:00:00Z",
                    "movie": {"title": "Heat", "year": 1995, "ids": {"imdb": "tt0113277", "tmdb": 949}},
                }
            ],
            "ratings": [
                {
                    "rating": 9,
                    "movie": {"title": "Heat", "year": 1995, "ids": {"imdb": "tt0113277", "tmdb": 949}},
                }
            ],
        },
    )
    bundle2 = load_offline_export(combined_path)
    assert len(bundle2.watches) == 1
    assert len(bundle2.ratings) == 1


def test_load_offline_error_cases(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_offline_export(tmp_path / "missing.zip")

    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_text("not a zip", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid ZIP"):
        load_offline_export(bad_zip)

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="No JSON files"):
        load_offline_export(empty_dir)
