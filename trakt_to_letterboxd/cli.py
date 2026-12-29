"""Command-line interface for migrating Trakt.tv movie data to Letterboxd CSVs."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .converter import convert_bundle
from .exporter import ExportReport, write_letterboxd_csvs
from .offline_loader import load_offline_export
from .trakt_client import (
    DEFAULT_PAGE_LIMIT,
    DEFAULT_TIMEOUT,
    OAuthToken,
    TraktAPIError,
    TraktAuthError,
    TraktClient,
    load_token_file,
    save_token_file,
)


def load_dotenv(path: Path) -> None:
    """Load KEY=VALUE pairs from a local .env file without overriding existing env vars."""
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="trakt-to-letterboxd",
        description=(
            "Export Trakt.tv movie watch history, ratings, watchlist, and custom lists "
            "into Letterboxd-compatible UTF-8 CSV files."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    source_group = parser.add_argument_group("data source")
    source_group.add_argument(
        "--from-export",
        type=Path,
        metavar="PATH",
        help=(
            "Convert an offline Trakt GDPR data export (.zip, extracted directory, or .json) "
            "without needing Trakt API credentials."
        ),
    )
    source_group.add_argument(
        "--username",
        default=None,
        help=(
            "Trakt username/slug to export (or 'me' when authenticated). "
            "Falls back to TRAKT_USERNAME."
        ),
    )

    api_group = parser.add_argument_group("Trakt API & OAuth")
    api_group.add_argument(
        "--client-id",
        default=None,
        help="Trakt API Client ID (falls back to TRAKT_CLIENT_ID).",
    )
    api_group.add_argument(
        "--client-secret",
        default=None,
        help=(
            "Trakt API Client Secret, required only for OAuth Device Flow / token refresh "
            "(falls back to TRAKT_CLIENT_SECRET)."
        ),
    )
    api_group.add_argument(
        "--access-token",
        default=None,
        help="Existing Trakt OAuth access token (falls back to TRAKT_ACCESS_TOKEN).",
    )
    api_group.add_argument(
        "--auth",
        action="store_true",
        help="Authenticate using Trakt OAuth 2.0 Device Flow (required for private profiles).",
    )
    api_group.add_argument(
        "--token-file",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "Optional JSON file path to load/save OAuth tokens for reuse and automatic refresh "
            "(never stores client_secret)."
        ),
    )
    api_group.add_argument(
        "--page-limit",
        type=int,
        default=DEFAULT_PAGE_LIMIT,
        help=f"Items per Trakt API page (1-250, default: {DEFAULT_PAGE_LIMIT}).",
    )
    api_group.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"HTTP timeout in seconds (default: {DEFAULT_TIMEOUT:g}).",
    )

    export_group = parser.add_argument_group("export options")
    export_group.add_argument(
        "--output-dir",
        type=Path,
        default=Path("letterboxd-export"),
        metavar="DIR",
        help="Destination directory for generated CSV files (default: ./letterboxd-export).",
    )
    export_group.add_argument(
        "--include-watchlist",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Include watchlist export (use --no-include-watchlist to skip).",
    )
    export_group.add_argument(
        "--include-lists",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Include custom movie lists export (use --no-include-lists to skip).",
    )
    export_group.add_argument(
        "--split-limit",
        type=int,
        default=None,
        metavar="N",
        help=(
            "Optional maximum number of rows per CSV file (e.g. 1900). "
            "Files are also automatically split before Letterboxd's 1 MB upload limit."
        ),
    )
    export_group.add_argument(
        "--timezone",
        default="UTC",
        help="IANA timezone used to format WatchedDate from Trakt UTC timestamps (default: UTC).",
    )
    export_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch/load and convert data without writing any CSV files to disk.",
    )
    export_group.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose diagnostic logging.",
    )

    return parser


def _print_device_prompt(verification_url: str, user_code: str, expires_in: int) -> None:
    minutes = max(1, expires_in // 60)
    print("-" * 60)
    print("Trakt OAuth Device Authorization")
    print(f"1. Open: {verification_url}")
    print(f"2. Enter code: {user_code}")
    print(f"Waiting up to {minutes} minute(s) for approval...")
    print("-" * 60)


def _format_report(report: ExportReport, source: str) -> str:
    mode = "DRY RUN (no files written)" if report.dry_run else "EXPORT COMPLETE"
    lines = [
        f"=== {mode} ===",
        f"Source: {source}",
        f"Output directory: {report.output_dir}",
    ]

    if not report.files:
        lines.append("No movie entries were found to export.")
        return "\n".join(lines)

    lines.append("")
    lines.append("Files:")
    for item in report.files:
        size_kb = item.byte_size / 1024
        verb = "would write" if not item.written else "wrote"
        lines.append(
            f"  - [{item.category}] {verb} {item.path} "
            f"({item.row_count} rows, {size_kb:.1f} KB)"
        )

    lines.append("")
    lines.append(f"Rewatches detected: {report.rewatch_count}")
    if report.duplicate_watches_skipped:
        lines.append(f"Duplicate watch events deduplicated: {report.duplicate_watches_skipped}")
    if report.unlogged_rated_count:
        lines.append(
            f"Note: {report.unlogged_rated_count} rated movie(s) had no watch history date; "
            "import letterboxd-ratings.csv in addition to letterboxd-diary.csv to preserve them."
        )
    return "\n".join(lines)


def _resolve_oauth_token(
    client: TraktClient,
    *,
    use_auth: bool,
    token_file: Path | None,
) -> OAuthToken | None:
    """Load, refresh, or acquire an OAuth token as requested."""
    cached = load_token_file(token_file) if token_file else None
    if cached and not client.access_token:
        if cached.is_expired():
            if cached.refresh_token and client.client_secret:
                logging.getLogger(__name__).info("Refreshing expired Trakt OAuth token...")
                try:
                    refreshed = client.refresh_access_token(cached.refresh_token)
                    if token_file:
                        save_token_file(token_file, refreshed)
                    return refreshed
                except TraktAuthError:
                    if not use_auth:
                        raise
                    logging.getLogger(__name__).warning(
                        "Cached token refresh failed; starting OAuth Device Flow."
                    )
        else:
            client.access_token = cached.access_token
            return cached

    if use_auth and not client.access_token:
        token = client.authenticate_device(on_code=_print_device_prompt)
        if token_file:
            save_token_file(token_file, token)
        return token

    return cached


def run(argv: Sequence[str] | None = None, *, client: TraktClient | None = None) -> int:
    """Execute the CLI and return a process exit code."""
    load_dotenv(Path.cwd() / ".env")
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )

    if args.split_limit is not None and args.split_limit < 1:
        print("Error: --split-limit must be a positive integer.", file=sys.stderr)
        return 2

    try:
        if args.from_export is not None:
            bundle = load_offline_export(
                args.from_export,
                include_watchlist=args.include_watchlist,
                include_lists=args.include_lists,
            )
        else:
            client_id = args.client_id or os.environ.get("TRAKT_CLIENT_ID")
            client_secret = args.client_secret or os.environ.get("TRAKT_CLIENT_SECRET")
            access_token = args.access_token or os.environ.get("TRAKT_ACCESS_TOKEN")
            username = args.username or os.environ.get("TRAKT_USERNAME")

            if client is None:
                if not client_id:
                    print(
                        "Error: Missing Trakt Client ID. Pass --client-id, set TRAKT_CLIENT_ID, "
                        "or use --from-export <path> to convert an offline Trakt export.",
                        file=sys.stderr,
                    )
                    return 2

                client = TraktClient(
                    client_id=client_id,
                    client_secret=client_secret,
                    access_token=access_token,
                    timeout=args.timeout,
                    page_limit=args.page_limit,
                )
                _resolve_oauth_token(
                    client,
                    use_auth=args.auth,
                    token_file=args.token_file,
                )

            effective_username = username or ("me" if client.access_token else None)
            if not effective_username:
                print(
                    "Error: Specify --username <trakt_user> for a public profile, "
                    "or pass --auth to export your own (including private) account.",
                    file=sys.stderr,
                )
                return 2

            bundle = client.fetch_bundle(
                username=effective_username,
                include_watchlist=args.include_watchlist,
                include_lists=args.include_lists,
            )

        converted = convert_bundle(bundle, tz_name=args.timezone)
        report = write_letterboxd_csvs(
            converted,
            args.output_dir,
            split_limit=args.split_limit,
            dry_run=args.dry_run,
        )
    except (TraktAuthError, TraktAPIError, FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(_format_report(report, bundle.source))
    return 0


def main() -> None:
    """Console script entry point."""
    raise SystemExit(run())


if __name__ == "__main__":
    main()
