"""UTF-8 CSV writer with Letterboxd file-size/row splitting and dry-run support."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from .converter import (
    DIARY_COLUMNS,
    LIST_COLUMNS,
    RATINGS_COLUMNS,
    WATCHED_COLUMNS,
    WATCHLIST_COLUMNS,
    ConvertedExport,
)

# Letterboxd enforces a 1 MB CSV upload limit; default to 950 KB for a safe margin.
LETTERBOXD_MAX_FILE_BYTES = 950_000
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)


@dataclass(frozen=True)
class ExportedFile:
    """Metadata for a generated (or planned, in dry-run mode) CSV file."""

    category: str
    path: Path
    row_count: int
    byte_size: int
    written: bool


@dataclass
class ExportReport:
    """Summary of an export run."""

    output_dir: Path
    dry_run: bool
    files: list[ExportedFile] = field(default_factory=list)
    rewatch_count: int = 0
    unlogged_rated_count: int = 0
    duplicate_watches_skipped: int = 0

    @property
    def total_rows(self) -> int:
        return sum(f.row_count for f in self.files)


def sanitize_slug(slug: str, fallback: str = "list") -> str:
    """Sanitize a custom list slug into a safe cross-platform filename stem."""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", slug.strip().lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-_")
    if not cleaned:
        cleaned = fallback
    if cleaned in _WINDOWS_RESERVED_NAMES:
        cleaned = f"{cleaned}-list"
    return cleaned[:80]


def _encode_csv_chunk(rows: Sequence[dict[str, str]], fieldnames: Sequence[str]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=fieldnames,
        extrasaction="ignore",
        lineterminator="\n",
    )
    writer.writeheader()
    for row in rows:
        writer.writerow({col: row.get(col, "") for col in fieldnames})
    return buf.getvalue().encode("utf-8")


def _encode_single_row(row: dict[str, str], fieldnames: Sequence[str]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=fieldnames,
        extrasaction="ignore",
        lineterminator="\n",
    )
    writer.writerow({col: row.get(col, "") for col in fieldnames})
    return buf.getvalue().encode("utf-8")


def split_rows_for_csv(
    rows: Sequence[dict[str, str]],
    fieldnames: Sequence[str],
    *,
    split_limit: int | None = None,
    max_bytes: int = LETTERBOXD_MAX_FILE_BYTES,
) -> list[list[dict[str, str]]]:
    """Split CSV rows into chunks obeying both row-count and byte-size limits."""
    if not rows:
        return []
    if split_limit is not None and split_limit < 1:
        raise ValueError("split_limit must be a positive integer.")

    header_bytes = len(_encode_csv_chunk([], fieldnames))
    chunks: list[list[dict[str, str]]] = []
    current_chunk: list[dict[str, str]] = []
    current_bytes = header_bytes

    for row in rows:
        row_bytes = len(_encode_single_row(row, fieldnames))
        exceeds_rows = split_limit is not None and len(current_chunk) >= split_limit
        exceeds_bytes = bool(current_chunk) and max_bytes > 0 and (current_bytes + row_bytes > max_bytes)

        if exceeds_rows or exceeds_bytes:
            chunks.append(current_chunk)
            current_chunk = [row]
            current_bytes = header_bytes + row_bytes
        else:
            current_chunk.append(row)
            current_bytes += row_bytes

    if current_chunk:
        chunks.append(current_chunk)

    return chunks


def _write_dataset(
    *,
    category: str,
    base_path: Path,
    rows: Sequence[dict[str, str]],
    fieldnames: Sequence[str],
    split_limit: int | None,
    max_bytes: int,
    dry_run: bool,
) -> list[ExportedFile]:
    chunks = split_rows_for_csv(rows, fieldnames, split_limit=split_limit, max_bytes=max_bytes)
    if not chunks:
        return []

    exported: list[ExportedFile] = []
    multiple = len(chunks) > 1
    for idx, chunk in enumerate(chunks, start=1):
        if multiple:
            target = base_path.with_name(f"{base_path.stem}-part{idx}{base_path.suffix}")
        else:
            target = base_path

        payload = _encode_csv_chunk(chunk, fieldnames)
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)

        exported.append(
            ExportedFile(
                category=category,
                path=target,
                row_count=len(chunk),
                byte_size=len(payload),
                written=not dry_run,
            )
        )
    return exported


def write_letterboxd_csvs(
    converted: ConvertedExport,
    output_dir: Path,
    *,
    split_limit: int | None = None,
    max_bytes: int = LETTERBOXD_MAX_FILE_BYTES,
    dry_run: bool = False,
) -> ExportReport:
    """Write all non-empty Letterboxd CSV files to output_dir (or simulate if dry_run)."""
    report = ExportReport(
        output_dir=output_dir,
        dry_run=dry_run,
        rewatch_count=converted.rewatch_count,
        unlogged_rated_count=converted.unlogged_rated_count,
        duplicate_watches_skipped=converted.duplicate_watches_skipped,
    )

    datasets: list[tuple[str, Path, Sequence[dict[str, str]], Sequence[str]]] = [
        ("diary", output_dir / "letterboxd-diary.csv", converted.diary_rows, DIARY_COLUMNS),
        ("ratings", output_dir / "letterboxd-ratings.csv", converted.ratings_rows, RATINGS_COLUMNS),
        ("watched", output_dir / "letterboxd-watched.csv", converted.watched_rows, WATCHED_COLUMNS),
        (
            "watchlist",
            output_dir / "letterboxd-watchlist.csv",
            converted.watchlist_rows,
            WATCHLIST_COLUMNS,
        ),
    ]

    for category, path, rows, columns in datasets:
        report.files.extend(
            _write_dataset(
                category=category,
                base_path=path,
                rows=rows,
                fieldnames=columns,
                split_limit=split_limit,
                max_bytes=max_bytes,
                dry_run=dry_run,
            )
        )

    used_slugs: set[str] = set()
    for raw_slug in sorted(converted.list_rows.keys()):
        rows = converted.list_rows[raw_slug]
        base_slug = sanitize_slug(raw_slug)
        unique_slug = base_slug
        suffix = 2
        while unique_slug in used_slugs:
            unique_slug = f"{base_slug}-{suffix}"
            suffix += 1
        used_slugs.add(unique_slug)

        report.files.extend(
            _write_dataset(
                category=f"list:{converted.list_titles.get(raw_slug, raw_slug)}",
                base_path=output_dir / "lists" / f"{unique_slug}.csv",
                rows=rows,
                fieldnames=LIST_COLUMNS,
                split_limit=split_limit,
                max_bytes=max_bytes,
                dry_run=dry_run,
            )
        )

    return report
