"""End-to-end CLI smoke tests and flag/error behavior verification."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from trakt_to_letterboxd import cli
from trakt_to_letterboxd.converter import DIARY_COLUMNS, WATCHLIST_COLUMNS
from trakt_to_letterboxd.trakt_client import TraktClient

REPO_ROOT = Path(__file__).resolve().parent.parent


def _create_fixture_zip(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "history-1.json",
            json.dumps(
                [
                    {
                        "id": 1,
                        "watched_at": "2023-01-10T20:00:00Z",
                        "type": "movie",
                        "movie": {
                            "title": "Dune",
                            "year": 2021,
                            "ids": {"imdb": "tt1160419", "tmdb": 438631},
                        },
                    },
                    {
                        "id": 2,
                        "watched_at": "2024-02-28T20:00:00Z",
                        "type": "movie",
                        "movie": {
                            "title": "Dune",
                            "year": 2021,
                            "ids": {"imdb": "tt1160419", "tmdb": 438631},
                        },
                    },
                ]
            ),
        )
        zf.writestr(
            "ratings-movies.json",
            json.dumps(
                [
                    {
                        "rated_at": "2024-02-28T23:00:00Z",
                        "rating": 9,
                        "type": "movie",
                        "movie": {
                            "title": "Dune",
                            "year": 2021,
                            "ids": {"imdb": "tt1160419", "tmdb": 438631},
                        },
                    }
                ]
            ),
        )
        zf.writestr(
            "watchlist.json",
            json.dumps(
                [
                    {
                        "type": "movie",
                        "movie": {
                            "title": "Anora",
                            "year": 2024,
                            "ids": {"imdb": "tt28607951", "tmdb": 1064213},
                        },
                    }
                ]
            ),
        )
        zf.writestr(
            "lists.json",
            json.dumps(
                [
                    {
                        "list": {"name": "Sci-Fi", "ids": {"slug": "sci-fi"}},
                        "items": [
                            {
                                "type": "movie",
                                "movie": {
                                    "title": "Interstellar",
                                    "year": 2014,
                                    "ids": {"imdb": "tt0816692", "tmdb": 157336},
                                },
                            }
                        ],
                    }
                ]
            ),
        )
    return path


def test_cli_help_via_subprocess() -> None:
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "trakt_to_letterboxd_migrator.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    for expected in (
        "--username",
        "--client-id",
        "--client-secret",
        "--auth",
        "--from-export",
        "--output-dir",
        "--include-watchlist",
        "--include-lists",
        "--dry-run",
        "--split-limit",
    ):
        assert expected in proc.stdout


def test_cli_end_to_end_offline_export_subprocess(tmp_path: Path) -> None:
    fixture_zip = _create_fixture_zip(tmp_path / "trakt-export.zip")
    out_dir = tmp_path / "out"

    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "trakt_to_letterboxd_migrator.py"),
            "--from-export",
            str(fixture_zip),
            "--output-dir",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "EXPORT COMPLETE" in proc.stdout
    assert "Rewatches detected: 1" in proc.stdout

    diary_path = out_dir / "letterboxd-diary.csv"
    watchlist_path = out_dir / "letterboxd-watchlist.csv"
    list_path = out_dir / "lists" / "sci-fi.csv"
    assert diary_path.is_file()
    assert watchlist_path.is_file()
    assert list_path.is_file()

    with diary_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames or ()) == DIARY_COLUMNS
        rows = list(reader)
    assert len(rows) == 2
    assert rows[0]["WatchedDate"] == "2023-01-10"
    assert rows[0]["Rewatch"] == ""
    assert rows[1]["WatchedDate"] == "2024-02-28"
    assert rows[1]["Rewatch"] == "true"
    assert rows[1]["Rating10"] == "9"

    with watchlist_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames or ()) == WATCHLIST_COLUMNS
        wl_rows = list(reader)
    assert len(wl_rows) == 1
    assert wl_rows[0]["Title"] == "Anora"


def test_cli_dry_run_and_toggle_flags(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fixture_zip = _create_fixture_zip(tmp_path / "trakt-export.zip")
    out_dir = tmp_path / "dry-out"

    code = cli.run(
        [
            "--from-export",
            str(fixture_zip),
            "--output-dir",
            str(out_dir),
            "--no-include-watchlist",
            "--no-include-lists",
            "--dry-run",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "DRY RUN" in captured.out
    assert "letterboxd-watchlist.csv" not in captured.out
    assert "sci-fi.csv" not in captured.out
    assert not out_dir.exists()


def test_cli_missing_credentials_returns_exit_2(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    for var in ("TRAKT_CLIENT_ID", "TRAKT_CLIENT_SECRET", "TRAKT_ACCESS_TOKEN", "TRAKT_USERNAME"):
        monkeypatch.delenv(var, raising=False)

    code = cli.run(["--username", "someone"])
    captured = capsys.readouterr()
    assert code == 2
    assert "Missing Trakt Client ID" in captured.err


def test_cli_dotenv_does_not_override_existing_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        'TRAKT_CLIENT_ID="from-dotenv"\nTRAKT_USERNAME=dotenv_user\n# comment\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("TRAKT_CLIENT_ID", "from-process-env")
    monkeypatch.delenv("TRAKT_USERNAME", raising=False)

    cli.load_dotenv(env_file)
    assert cli.os.environ["TRAKT_CLIENT_ID"] == "from-process-env"
    assert cli.os.environ["TRAKT_USERNAME"] == "dotenv_user"


def test_cli_with_mocked_trakt_client(tmp_path: Path) -> None:
    class StubSession:
        def request(self, method: str, url: str, **kwargs: object) -> object:
            class Resp:
                status_code = 200
                headers = {"X-Pagination-Page-Count": "1"}
                text = "[]"

                def json(self) -> list[dict[str, object]]:
                    if url.endswith("/history/movies"):
                        return [
                            {
                                "id": 1,
                                "watched_at": "2025-04-01T19:00:00Z",
                                "movie": {
                                    "title": "Arrival",
                                    "year": 2016,
                                    "ids": {"imdb": "tt2543164", "tmdb": 329865},
                                },
                            }
                        ]
                    return []

            return Resp()

    client = TraktClient(client_id="test-cid", session=StubSession())  # type: ignore[arg-type]
    out_dir = tmp_path / "api-out"

    code = cli.run(
        [
            "--username",
            "public_fan",
            "--output-dir",
            str(out_dir),
            "--no-include-watchlist",
            "--no-include-lists",
        ],
        client=client,
    )
    assert code == 0
    assert (out_dir / "letterboxd-diary.csv").is_file()


def test_cli_token_file_refresh_fallback_to_device_auth(tmp_path: Path) -> None:
    token_file = tmp_path / "token.json"
    token_file.write_text(
        json.dumps(
            {
                "access_token": "expired-token",
                "refresh_token": "revoked-refresh",
                "expires_in": 60,
                "created_at": 1000,
            }
        ),
        encoding="utf-8",
    )

    class FallbackSession:
        def __init__(self) -> None:
            self.step = 0

        def request(self, method: str, url: str, **kwargs: object) -> object:
            self.step += 1

            class Resp:
                def __init__(self, status: int, data: object) -> None:
                    self.status_code = status
                    self._data = data
                    self.headers: dict[str, str] = {}
                    self.text = json.dumps(data)

                def json(self) -> object:
                    return self._data

            if url.endswith("/oauth/token"):
                return Resp(401, {"error": "invalid_grant"})
            if url.endswith("/oauth/device/code"):
                return Resp(
                    200,
                    {
                        "device_code": "dev-1",
                        "user_code": "WXYZ-9999",
                        "verification_url": "https://trakt.tv/activate",
                        "expires_in": 300,
                        "interval": 1,
                    },
                )
            if url.endswith("/oauth/device/token"):
                return Resp(
                    200,
                    {
                        "access_token": "fresh-device-token",
                        "refresh_token": "fresh-refresh",
                        "expires_in": 7776000,
                        "created_at": 1900000000,
                    },
                )
            raise AssertionError(f"Unexpected URL: {url}")

    client = TraktClient(
        client_id="cid",
        client_secret="csec",
        session=FallbackSession(),  # type: ignore[arg-type]
        sleep_fn=lambda _: None,
    )
    resolved = cli._resolve_oauth_token(client, use_auth=True, token_file=token_file)
    assert resolved is not None
    assert resolved.access_token == "fresh-device-token"
    saved = json.loads(token_file.read_text(encoding="utf-8"))
    assert saved["access_token"] == "fresh-device-token"
    assert "csec" not in token_file.read_text(encoding="utf-8")
