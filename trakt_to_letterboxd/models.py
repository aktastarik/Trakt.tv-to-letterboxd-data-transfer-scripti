"""Typed data models for Trakt movies, user activity, and Letterboxd exports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _clean_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


@dataclass(frozen=True)
class Movie:
    """Normalized movie metadata from Trakt."""

    title: str = ""
    year: int | None = None
    imdb_id: str | None = None
    tmdb_id: int | None = None
    trakt_id: int | None = None
    slug: str | None = None

    @classmethod
    def from_trakt_movie(cls, data: Mapping[str, Any] | None) -> Movie | None:
        """Build a Movie from a Trakt movie object (API v2 or GDPR export)."""
        if not isinstance(data, Mapping):
            return None

        ids = data.get("ids")
        ids_map = ids if isinstance(ids, Mapping) else {}

        title = _clean_str(data.get("title")) or ""
        year = _clean_int(data.get("year"))
        imdb_id = _clean_str(ids_map.get("imdb") or data.get("imdb_id") or data.get("imdb"))
        tmdb_id = _clean_int(ids_map.get("tmdb") or data.get("tmdb_id") or data.get("tmdb"))
        trakt_id = _clean_int(ids_map.get("trakt") or data.get("trakt_id"))
        slug = _clean_str(ids_map.get("slug") or data.get("slug"))

        movie = cls(
            title=title,
            year=year,
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            trakt_id=trakt_id,
            slug=slug,
        )
        return movie if movie.has_usable_identifier() else None

    def has_usable_identifier(self) -> bool:
        """Return True if Letterboxd can match this movie via ID or title."""
        return bool(self.tmdb_id is not None or self.imdb_id or self.title)

    def canonical_key(self) -> str:
        """Stable identifier for matching ratings, rewatches, and deduplication."""
        if self.imdb_id:
            return f"imdb:{self.imdb_id.lower()}"
        if self.tmdb_id is not None:
            return f"tmdb:{self.tmdb_id}"
        if self.trakt_id is not None:
            return f"trakt:{self.trakt_id}"
        return f"title:{self.title.casefold()}|{self.year or ''}"

    def merge_missing(self, other: Movie) -> Movie:
        """Fill missing fields from another representation of the same movie."""
        return Movie(
            title=self.title or other.title,
            year=self.year if self.year is not None else other.year,
            imdb_id=self.imdb_id or other.imdb_id,
            tmdb_id=self.tmdb_id if self.tmdb_id is not None else other.tmdb_id,
            trakt_id=self.trakt_id if self.trakt_id is not None else other.trakt_id,
            slug=self.slug or other.slug,
        )


@dataclass(frozen=True)
class WatchEntry:
    """A single movie watch event (or undated watched record)."""

    movie: Movie
    watched_at: str | None = None
    entry_id: int | None = None
    action: str | None = None


@dataclass(frozen=True)
class RatingEntry:
    """A movie rating on Trakt's 1-10 integer scale."""

    movie: Movie
    rating: int
    rated_at: str | None = None


@dataclass(frozen=True)
class WatchlistEntry:
    """A movie saved in the watchlist or a custom list."""

    movie: Movie
    listed_at: str | None = None
    notes: str | None = None


@dataclass
class CustomList:
    """A Trakt custom list filtered to movie items."""

    name: str
    slug: str
    description: str = ""
    items: list[WatchlistEntry] = field(default_factory=list)


@dataclass
class ExportBundle:
    """Complete Trakt movie dataset fetched from API or loaded from offline export."""

    watches: list[WatchEntry] = field(default_factory=list)
    ratings: list[RatingEntry] = field(default_factory=list)
    watchlist: list[WatchlistEntry] = field(default_factory=list)
    lists: list[CustomList] = field(default_factory=list)
    source: str = ""
