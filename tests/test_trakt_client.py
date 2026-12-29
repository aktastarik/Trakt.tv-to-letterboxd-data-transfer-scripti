"""Tests for Trakt API v2 client: headers, pagination, retries, errors, and OAuth."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import requests

from trakt_to_letterboxd.trakt_client import (
    OAuthToken,
    TraktAPIError,
    TraktAuthError,
    TraktClient,
    TraktNotFoundError,
    TraktPrivateProfileError,
    TraktRateLimitError,
    load_token_file,
    save_token_file,
)


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        json_data: Any = None,
        headers: dict[str, str] | None = None,
        text: str | None = None,
    ) -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.headers = headers or {}
        if text is not None:
            self.text = text
        elif json_data is not None:
            self.text = json.dumps(json_data)
        else:
            self.text = ""

    def json(self) -> Any:
        return self._json_data


class FakeSession:
    def __init__(self, responses: list[FakeResponse | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json: Any = None,
        timeout: float | None = None,
    ) -> FakeResponse:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers or {}),
                "params": dict(params or {}),
                "json": json,
                "timeout": timeout,
            }
        )
        if not self._responses:
            raise AssertionError(f"Unexpected extra HTTP request: {method} {url}")
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def _movie_payload(
    title: str,
    year: int,
    *,
    imdb: str | None = None,
    tmdb: int | None = None,
    trakt: int | None = None,
) -> dict[str, Any]:
    return {
        "title": title,
        "year": year,
        "ids": {"imdb": imdb, "tmdb": tmdb, "trakt": trakt},
    }


def test_required_trakt_v2_headers_and_timeout() -> None:
    session = FakeSession(
        [
            FakeResponse(
                200,
                json_data=[],
                headers={"X-Pagination-Page-Count": "1"},
            )
        ]
    )
    client = TraktClient(
        client_id="my-client-id",
        access_token="my-access-token",
        timeout=15.0,
        session=session,  # type: ignore[arg-type]
    )

    client.fetch_movie_history("me")

    assert len(session.calls) == 1
    call = session.calls[0]
    assert call["timeout"] == 15.0
    assert call["headers"]["trakt-api-version"] == "2"
    assert call["headers"]["trakt-api-key"] == "my-client-id"
    assert call["headers"]["Content-Type"] == "application/json"
    assert call["headers"]["Authorization"] == "Bearer my-access-token"
    assert "TraktToLetterboxd/" in call["headers"]["User-Agent"]
    assert "python-requests" not in call["headers"]["User-Agent"]


def test_pagination_fetches_all_pages_and_clamps_limit() -> None:
    page1 = [
        {
            "id": 1,
            "watched_at": "2024-01-01T20:00:00.000Z",
            "movie": _movie_payload("Movie One", 2020, imdb="tt0000001", tmdb=101),
        }
    ]
    page2 = [
        {
            "id": 2,
            "watched_at": "2024-01-02T20:00:00.000Z",
            "movie": _movie_payload("Movie Two", 2021, imdb=None, tmdb=102),
        }
    ]
    page3 = [
        {
            "id": 3,
            "watched_at": "2024-01-03T20:00:00.000Z",
            "movie": _movie_payload("Movie Three", 2022, imdb="tt0000003", tmdb=103),
        }
    ]
    session = FakeSession(
        [
            FakeResponse(200, json_data=page1, headers={"X-Pagination-Page-Count": "3"}),
            FakeResponse(200, json_data=page2, headers={"X-Pagination-Page-Count": "3"}),
            FakeResponse(200, json_data=page3, headers={"X-Pagination-Page-Count": "3"}),
        ]
    )
    client = TraktClient(
        client_id="cid",
        page_limit=999,  # Should clamp to 250
        session=session,  # type: ignore[arg-type]
    )

    entries = client.fetch_movie_history("publicuser")

    assert len(entries) == 3
    assert [e.movie.title for e in entries] == ["Movie One", "Movie Two", "Movie Three"]
    # Movie Two has no imdbID but has tmdbID and must NOT be dropped.
    assert entries[1].movie.imdb_id is None
    assert entries[1].movie.tmdb_id == 102
    assert [c["params"]["page"] for c in session.calls] == [1, 2, 3]
    assert all(c["params"]["limit"] == 250 for c in session.calls)
    assert "Authorization" not in session.calls[0]["headers"]


def test_http_429_respects_retry_after_and_exponential_backoff() -> None:
    sleeps: list[float] = []
    session = FakeSession(
        [
            FakeResponse(429, headers={"Retry-After": "3"}, text="rate limited"),
            FakeResponse(429, headers={}, text="rate limited again"),
            FakeResponse(200, json_data=[], headers={"X-Pagination-Page-Count": "1"}),
        ]
    )
    client = TraktClient(
        client_id="cid",
        backoff_base=1.0,
        max_retries=3,
        session=session,  # type: ignore[arg-type]
        sleep_fn=sleeps.append,
    )

    result = client.fetch_movie_history("alice")
    assert result == []
    assert sleeps == [3.0, 2.0]


def test_http_429_exhausted_raises_rate_limit_error() -> None:
    sleeps: list[float] = []
    session = FakeSession(
        [
            FakeResponse(429, headers={"Retry-After": "1"}),
            FakeResponse(429, headers={"Retry-After": "1"}),
        ]
    )
    client = TraktClient(
        client_id="cid",
        max_retries=1,
        session=session,  # type: ignore[arg-type]
        sleep_fn=sleeps.append,
    )

    with pytest.raises(TraktRateLimitError) as exc_info:
        client.fetch_movie_history("alice")
    assert exc_info.value.status_code == 429
    assert len(sleeps) == 1


def test_transient_5xx_and_network_errors_retry_cleanly() -> None:
    sleeps: list[float] = []
    session = FakeSession(
        [
            requests.Timeout("read timed out"),
            FakeResponse(503, text="service unavailable"),
            FakeResponse(200, json_data=[], headers={"X-Pagination-Page-Count": "0"}),
        ]
    )
    client = TraktClient(
        client_id="cid",
        max_retries=3,
        backoff_base=0.5,
        session=session,  # type: ignore[arg-type]
        sleep_fn=sleeps.append,
    )

    assert client.fetch_movie_history("alice") == []
    assert sleeps == [0.5, 1.0]


def test_network_error_exhausted_raises_trakt_api_error_without_unbound_local() -> None:
    session = FakeSession([requests.ConnectionError("dns failed")])
    client = TraktClient(
        client_id="cid",
        max_retries=0,
        session=session,  # type: ignore[arg-type]
        sleep_fn=lambda _: None,
    )

    with pytest.raises(TraktAPIError, match="Network error contacting Trakt"):
        client.fetch_movie_history("alice")


@pytest.mark.parametrize("status_code", [401, 403])
def test_private_profile_error_without_oauth_gives_actionable_hint(status_code: int) -> None:
    session = FakeSession([FakeResponse(status_code, text="Forbidden")])
    client = TraktClient(client_id="cid", session=session)  # type: ignore[arg-type]

    with pytest.raises(TraktPrivateProfileError) as exc_info:
        client.fetch_movie_history("private_user")
    assert exc_info.value.status_code == status_code
    assert "--auth" in str(exc_info.value)


def test_invalid_token_401_and_missing_user_404() -> None:
    session_401 = FakeSession([FakeResponse(401, text="Unauthorized")])
    client_401 = TraktClient(
        client_id="cid",
        access_token="bad-token",
        session=session_401,  # type: ignore[arg-type]
    )
    with pytest.raises(TraktAuthError, match="401"):
        client_401.fetch_movie_history("me")

    session_404 = FakeSession([FakeResponse(404, text="Not Found")])
    client_404 = TraktClient(client_id="cid", session=session_404)  # type: ignore[arg-type]
    with pytest.raises(TraktNotFoundError, match="ghost_user"):
        client_404.fetch_movie_history("ghost_user")


def test_oauth_device_flow_pending_slowdown_and_success() -> None:
    sleeps: list[float] = []
    now = [0.0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    session = FakeSession(
        [
            FakeResponse(
                200,
                json_data={
                    "device_code": "dev-code-123",
                    "user_code": "ABCD-1234",
                    "verification_url": "https://trakt.tv/activate",
                    "expires_in": 600,
                    "interval": 5,
                },
            ),
            FakeResponse(400, text="pending"),
            FakeResponse(429, headers={"Retry-After": "12"}, text="slow down"),
            FakeResponse(
                200,
                json_data={
                    "access_token": "tok-abc",
                    "refresh_token": "ref-xyz",
                    "expires_in": 7776000,
                    "created_at": 1700000000,
                    "token_type": "Bearer",
                    "scope": "public",
                },
            ),
        ]
    )
    client = TraktClient(
        client_id="cid",
        client_secret="csec",
        session=session,  # type: ignore[arg-type]
        sleep_fn=fake_sleep,
        clock_fn=lambda: now[0],
    )

    prompts: list[tuple[str, str, int]] = []
    token = client.authenticate_device(on_code=lambda u, c, e: prompts.append((u, c, e)))

    assert prompts == [("https://trakt.tv/activate", "ABCD-1234", 600)]
    assert token.access_token == "tok-abc"
    assert token.refresh_token == "ref-xyz"
    assert client.access_token == "tok-abc"
    assert sleeps == [5, 12]
    assert session.calls[0]["url"] == "https://auth.trakt.tv/oauth/device/code"
    assert session.calls[1]["url"] == "https://auth.trakt.tv/oauth/device/token"


@pytest.mark.parametrize(
    ("status_code", "expected_fragment"),
    [
        (404, "Invalid device code"),
        (409, "already been used"),
        (410, "expired"),
        (418, "denied"),
    ],
)
def test_oauth_device_flow_terminal_errors(status_code: int, expected_fragment: str) -> None:
    session = FakeSession([FakeResponse(status_code, text="err")])
    client = TraktClient(
        client_id="cid",
        client_secret="csec",
        session=session,  # type: ignore[arg-type]
        sleep_fn=lambda _: None,
    )

    with pytest.raises(TraktAuthError, match=expected_fragment):
        client.poll_device_token(device_code="dev-1", interval=1, expires_in=60)


def test_token_refresh_and_secure_token_file_roundtrip(tmp_path: Path) -> None:
    session = FakeSession(
        [
            FakeResponse(
                200,
                json_data={
                    "access_token": "new-tok",
                    "refresh_token": "new-ref",
                    "expires_in": 7200,
                    "created_at": 1700010000,
                },
            )
        ]
    )
    client = TraktClient(
        client_id="cid",
        client_secret="super-secret",
        session=session,  # type: ignore[arg-type]
    )

    refreshed = client.refresh_access_token("old-ref")
    assert refreshed.access_token == "new-tok"
    assert session.calls[0]["url"] == "https://auth.trakt.tv/oauth/token"
    assert session.calls[0]["json"]["grant_type"] == "refresh_token"

    token_path = tmp_path / "tokens" / "trakt_token.json"
    save_token_file(token_path, refreshed)
    raw = token_path.read_text(encoding="utf-8")
    assert "super-secret" not in raw

    loaded = load_token_file(token_path)
    assert loaded is not None
    assert loaded.access_token == "new-tok"
    assert loaded.is_expired(now=1700010000 + 100) is False
    assert loaded.is_expired(now=1700010000 + 7200) is True


def test_fetch_bundle_collects_history_ratings_watchlist_and_lists() -> None:
    session = FakeSession(
        [
            FakeResponse(
                200,
                json_data=[
                    {
                        "id": 10,
                        "watched_at": "2025-02-10T18:00:00.000Z",
                        "movie": _movie_payload("Inception", 2010, imdb="tt1375666", tmdb=27205),
                    }
                ],
                headers={"X-Pagination-Page-Count": "1"},
            ),
            FakeResponse(
                200,
                json_data=[
                    {
                        "rated_at": "2025-02-10T20:00:00.000Z",
                        "rating": 9,
                        "movie": _movie_payload("Inception", 2010, imdb="tt1375666", tmdb=27205),
                    }
                ],
                headers={"X-Pagination-Page-Count": "1"},
            ),
            FakeResponse(
                200,
                json_data=[
                    {
                        "listed_at": "2025-03-01T10:00:00.000Z",
                        "movie": _movie_payload("Dune: Part Two", 2024, imdb="tt15239678", tmdb=693134),
                    }
                ],
                headers={"X-Pagination-Page-Count": "1"},
            ),
            FakeResponse(
                200,
                json_data=[
                    {"name": "Sci-Fi Gems", "ids": {"trakt": 55, "slug": "sci-fi-gems"}}
                ],
            ),
            FakeResponse(
                200,
                json_data=[
                    {
                        "listed_at": "2025-01-01T00:00:00.000Z",
                        "movie": _movie_payload("Arrival", 2016, imdb="tt2543164", tmdb=329865),
                    }
                ],
                headers={"X-Pagination-Page-Count": "1"},
            ),
        ]
    )
    client = TraktClient(
        client_id="cid",
        access_token="tok",
        session=session,  # type: ignore[arg-type]
    )

    bundle = client.fetch_bundle("me", include_watchlist=True, include_lists=True)

    assert len(bundle.watches) == 1
    assert len(bundle.ratings) == 1
    assert len(bundle.watchlist) == 1
    assert len(bundle.lists) == 1
    assert bundle.lists[0].slug == "sci-fi-gems"
    assert bundle.lists[0].items[0].movie.title == "Arrival"
