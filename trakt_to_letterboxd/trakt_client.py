"""Trakt API v2 client with pagination, rate-limit retries, and OAuth Device Flow."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import requests

from . import __version__
from .models import CustomList, ExportBundle, Movie, RatingEntry, WatchEntry, WatchlistEntry

logger = logging.getLogger(__name__)

TRAKT_API_BASE_URL = "https://api.trakt.tv"
TRAKT_AUTH_BASE_URL = "https://auth.trakt.tv"
DEFAULT_USER_AGENT = (
    f"TraktToLetterboxd/{__version__} "
    "(+https://github.com/aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti)"
)
DEFAULT_TIMEOUT = 30.0
DEFAULT_PAGE_LIMIT = 100
MAX_PAGE_LIMIT = 250
MAX_PAGINATION_PAGES = 10_000
TRANSIENT_STATUS_CODES = frozenset({500, 502, 503, 504, 520, 521, 522, 524})


class TraktAPIError(RuntimeError):
    """Base error for Trakt API requests."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        response_text: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response_text = response_text


class TraktAuthError(TraktAPIError):
    """Authentication or authorization error (missing/invalid credentials or token)."""


class TraktPrivateProfileError(TraktAPIError):
    """Raised when accessing a private Trakt profile without OAuth authentication."""


class TraktNotFoundError(TraktAPIError):
    """Raised when a Trakt username, list, or resource is not found."""


class TraktRateLimitError(TraktAPIError):
    """Raised when HTTP 429 retries are exhausted."""


@dataclass
class OAuthToken:
    """Trakt OAuth 2.0 token payload."""

    access_token: str
    refresh_token: str | None = None
    expires_in: int | None = None
    created_at: int | None = None
    token_type: str = "Bearer"
    scope: str = "public"

    def is_expired(self, *, now: float | None = None, leeway_seconds: int = 300) -> bool:
        """Return True if the token is expired (or within leeway_seconds of expiry)."""
        if self.created_at is None or self.expires_in is None:
            return False
        current = time.time() if now is None else now
        return current >= (self.created_at + self.expires_in - leeway_seconds)

    def to_dict(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_in": self.expires_in,
            "created_at": self.created_at,
            "token_type": self.token_type,
            "scope": self.scope,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OAuthToken | None:
        access_token = data.get("access_token")
        if not access_token or not isinstance(access_token, str):
            return None
        return cls(
            access_token=access_token,
            refresh_token=data.get("refresh_token"),
            expires_in=data.get("expires_in"),
            created_at=data.get("created_at"),
            token_type=str(data.get("token_type") or "Bearer"),
            scope=str(data.get("scope") or "public"),
        )


def load_token_file(path: Path) -> OAuthToken | None:
    """Load a cached OAuth token from a JSON file if present and valid."""
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read token file %s: %s", path, exc)
        return None
    if not isinstance(raw, dict):
        return None
    return OAuthToken.from_dict(raw)


def save_token_file(path: Path, token: OAuthToken) -> None:
    """Save OAuth token data (without client_secret) to disk with restrictive permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(token.to_dict(), indent=2) + "\n"
    path.write_text(payload, encoding="utf-8")
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
    except ValueError:
        return None
    return max(0.0, seconds)


def _parse_int_header(headers: Any, name: str) -> int | None:
    raw = headers.get(name)
    if raw is None:
        return None
    try:
        return int(str(raw).strip())
    except ValueError:
        return None


class TraktClient:
    """HTTP client for Trakt API v2 and OAuth 2.0 Device Flow."""

    def __init__(
        self,
        client_id: str,
        *,
        client_secret: str | None = None,
        access_token: str | None = None,
        api_base_url: str = TRAKT_API_BASE_URL,
        auth_base_url: str = TRAKT_AUTH_BASE_URL,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = 5,
        backoff_base: float = 1.0,
        page_limit: int = DEFAULT_PAGE_LIMIT,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if not client_id or not client_id.strip():
            raise TraktAuthError(
                "A Trakt Client ID is required. Set TRAKT_CLIENT_ID or pass --client-id."
            )
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip() if client_secret else None
        self.access_token = access_token.strip() if access_token else None
        self.api_base_url = api_base_url.rstrip("/")
        self.auth_base_url = auth_base_url.rstrip("/")
        self.user_agent = user_agent
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.backoff_base = max(0.1, backoff_base)
        self.page_limit = max(1, min(page_limit, MAX_PAGE_LIMIT))
        self.session = session or requests.Session()
        self._sleep = sleep_fn
        self._clock = clock_fn

    def build_headers(self, *, authenticated: bool = True) -> dict[str, str]:
        """Build required Trakt API v2 request headers."""
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "trakt-api-version": "2",
            "trakt-api-key": self.client_id,
            "User-Agent": self.user_agent,
        }
        if authenticated and self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        return headers

    def _compute_backoff(self, attempt: int, retry_after: float | None = None) -> float:
        exponential = self.backoff_base * (2**attempt)
        if retry_after is not None:
            return max(retry_after, self.backoff_base)
        return exponential

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        authenticated: bool = True,
        retry_on_rate_limit: bool = True,
        context_username: str | None = None,
    ) -> requests.Response:
        headers = self.build_headers(authenticated=authenticated)
        last_exc: Exception | None = None

        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    json=json_body,
                    timeout=self.timeout,
                )
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    delay = self._compute_backoff(attempt)
                    logger.warning(
                        "Network error contacting Trakt (%s). Retrying in %.1fs (%d/%d)...",
                        exc,
                        delay,
                        attempt + 1,
                        self.max_retries,
                    )
                    self._sleep(delay)
                    continue
                raise TraktAPIError(
                    f"Network error contacting Trakt after {self.max_retries + 1} attempts: {exc}"
                ) from exc
            except requests.RequestException as exc:
                raise TraktAPIError(f"Trakt request failed: {exc}") from exc

            status = response.status_code

            if status == 429 and retry_on_rate_limit:
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                if attempt < self.max_retries:
                    delay = self._compute_backoff(attempt, retry_after=retry_after)
                    logger.warning(
                        "Trakt rate limit hit (HTTP 429). Waiting %.1fs before retry (%d/%d)...",
                        delay,
                        attempt + 1,
                        self.max_retries,
                    )
                    self._sleep(delay)
                    continue
                raise TraktRateLimitError(
                    "Trakt API rate limit exceeded (HTTP 429) and retries were exhausted. "
                    "Wait a few minutes and try again.",
                    status_code=429,
                    response_text=response.text,
                )

            if status in TRANSIENT_STATUS_CODES:
                if attempt < self.max_retries:
                    delay = self._compute_backoff(attempt)
                    logger.warning(
                        "Transient Trakt server error (HTTP %d). Retrying in %.1fs (%d/%d)...",
                        status,
                        delay,
                        attempt + 1,
                        self.max_retries,
                    )
                    self._sleep(delay)
                    continue
                raise TraktAPIError(
                    f"Trakt API returned HTTP {status} after {self.max_retries + 1} attempts.",
                    status_code=status,
                    response_text=response.text,
                )

            if status == 401:
                if context_username and not self.access_token:
                    raise TraktPrivateProfileError(
                        f"Trakt profile '{context_username}' requires authentication (HTTP 401). "
                        "Run with --auth to sign in via OAuth Device Flow.",
                        status_code=401,
                        response_text=response.text,
                    )
                raise TraktAuthError(
                    "Trakt rejected the access token (HTTP 401 Unauthorized). "
                    "Re-authenticate with --auth or check your Trakt Client ID.",
                    status_code=401,
                    response_text=response.text,
                )

            if status == 403:
                if context_username and not self.access_token:
                    raise TraktPrivateProfileError(
                        f"Access denied for Trakt profile '{context_username}' (HTTP 403). "
                        "Either the profile is private (use --auth to log in) or your "
                        "Trakt Client ID is invalid.",
                        status_code=403,
                        response_text=response.text,
                    )
                raise TraktAuthError(
                    "Trakt API returned HTTP 403 Forbidden. Check that your Trakt Client ID "
                    "(trakt-api-key) is valid and your account has access to this resource.",
                    status_code=403,
                    response_text=response.text,
                )

            if status == 404:
                target = f"'{context_username}'" if context_username else url
                raise TraktNotFoundError(
                    f"Trakt resource {target} was not found (HTTP 404). "
                    "Check the Trakt username or slug.",
                    status_code=404,
                    response_text=response.text,
                )

            if status >= 400:
                raise TraktAPIError(
                    f"Trakt API error (HTTP {status}) for {url}: {response.text[:250]}",
                    status_code=status,
                    response_text=response.text,
                )

            return response

        raise TraktAPIError(f"Trakt request failed unexpectedly: {last_exc}")

    # ------------------------------------------------------------------
    # OAuth 2.0 Device Code Flow & Refresh
    # ------------------------------------------------------------------

    def request_device_code(self) -> dict[str, Any]:
        """Start Trakt OAuth 2.0 Device Flow and return verification details."""
        url = f"{self.auth_base_url}/oauth/device/code"
        response = self._request(
            "POST",
            url,
            json_body={"client_id": self.client_id},
            authenticated=False,
        )
        data = response.json()
        if not isinstance(data, dict) or "device_code" not in data or "user_code" not in data:
            raise TraktAuthError(
                "Unexpected response from Trakt device code endpoint.",
                status_code=response.status_code,
                response_text=response.text,
            )
        return data

    def poll_device_token(
        self,
        *,
        device_code: str,
        interval: int = 5,
        expires_in: int = 600,
    ) -> OAuthToken:
        """Poll Trakt until the user authorizes the device code or it expires."""
        if not self.client_secret:
            raise TraktAuthError(
                "A Trakt Client Secret is required for OAuth Device Flow. "
                "Set TRAKT_CLIENT_SECRET or pass --client-secret."
            )

        url = f"{self.auth_base_url}/oauth/device/token"
        payload = {
            "code": device_code,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
        }
        headers = self.build_headers(authenticated=False)
        poll_interval = max(1, int(interval))
        deadline = self._clock() + max(1, int(expires_in))

        while self._clock() < deadline:
            try:
                response = self.session.request(
                    method="POST",
                    url=url,
                    headers=headers,
                    json=payload,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise TraktAuthError(f"Network error polling Trakt device token: {exc}") from exc

            status = response.status_code
            if status == 200:
                token = OAuthToken.from_dict(response.json())
                if token is None:
                    raise TraktAuthError(
                        "Trakt returned HTTP 200 without an access_token.",
                        status_code=200,
                        response_text=response.text,
                    )
                self.access_token = token.access_token
                return token
            if status == 400:
                # Authorization pending: wait for interval before polling again.
                self._sleep(poll_interval)
                continue
            if status == 429:
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                poll_interval = int(max(poll_interval + 5, retry_after or 0))
                self._sleep(poll_interval)
                continue
            if status == 404:
                raise TraktAuthError(
                    "Invalid device code (HTTP 404). Restart authentication.",
                    status_code=404,
                    response_text=response.text,
                )
            if status == 409:
                raise TraktAuthError(
                    "This device code has already been used (HTTP 409). Restart authentication.",
                    status_code=409,
                    response_text=response.text,
                )
            if status == 410:
                raise TraktAuthError(
                    "The Trakt device code expired (HTTP 410). Run --auth again.",
                    status_code=410,
                    response_text=response.text,
                )
            if status == 418:
                raise TraktAuthError(
                    "Authorization was denied on Trakt (HTTP 418).",
                    status_code=418,
                    response_text=response.text,
                )
            raise TraktAuthError(
                f"Unexpected error polling Trakt device token (HTTP {status}): "
                f"{response.text[:250]}",
                status_code=status,
                response_text=response.text,
            )

        raise TraktAuthError("Timed out waiting for Trakt device authorization.")

    def authenticate_device(
        self,
        *,
        on_code: Callable[[str, str, int], None] | None = None,
    ) -> OAuthToken:
        """Run the full OAuth 2.0 Device Flow and store the resulting access token."""
        code_data = self.request_device_code()
        verification_url = str(code_data.get("verification_url", "https://trakt.tv/activate"))
        user_code = str(code_data["user_code"])
        expires_in = int(code_data.get("expires_in", 600))
        interval = int(code_data.get("interval", 5))

        if on_code is not None:
            on_code(verification_url, user_code, expires_in)

        return self.poll_device_token(
            device_code=str(code_data["device_code"]),
            interval=interval,
            expires_in=expires_in,
        )

    def refresh_access_token(self, refresh_token: str) -> OAuthToken:
        """Exchange a refresh token for a fresh OAuth access token."""
        if not self.client_secret:
            raise TraktAuthError(
                "A Trakt Client Secret is required to refresh an OAuth token."
            )
        url = f"{self.auth_base_url}/oauth/token"
        payload = {
            "refresh_token": refresh_token,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "redirect_uri": "urn:ietf:wg:oauth:2.0:oob",
            "grant_type": "refresh_token",
        }
        response = self._request("POST", url, json_body=payload, authenticated=False)
        token = OAuthToken.from_dict(response.json())
        if token is None:
            raise TraktAuthError(
                "Trakt token refresh succeeded without returning an access_token.",
                status_code=response.status_code,
                response_text=response.text,
            )
        self.access_token = token.access_token
        return token

    # ------------------------------------------------------------------
    # Paginated GET & User Endpoints
    # ------------------------------------------------------------------

    def get_paginated(
        self,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        limit: int | None = None,
        context_username: str | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch all pages of a Trakt API v2 endpoint using X-Pagination-Page-Count."""
        page = 1
        effective_limit = max(1, min(limit or self.page_limit, MAX_PAGE_LIMIT))
        results: list[dict[str, Any]] = []
        url = f"{self.api_base_url}{endpoint}"

        while page <= MAX_PAGINATION_PAGES:
            req_params = dict(params or {})
            req_params["page"] = page
            req_params["limit"] = effective_limit

            response = self._request(
                "GET",
                url,
                params=req_params,
                authenticated=True,
                context_username=context_username,
            )
            payload = response.json()
            if not isinstance(payload, list):
                raise TraktAPIError(
                    f"Expected a JSON array from {endpoint}, got {type(payload).__name__}.",
                    status_code=response.status_code,
                )

            results.extend(item for item in payload if isinstance(item, dict))

            page_count = _parse_int_header(response.headers, "X-Pagination-Page-Count")
            if page_count is None:
                # Non-paginated endpoint.
                break
            if page_count == 0 or page >= page_count or not payload:
                break
            page += 1

        return results

    def _user_path_segment(self, username: str) -> str:
        cleaned = username.strip()
        if cleaned == "me":
            if not self.access_token:
                raise TraktAuthError(
                    "Accessing 'me' requires OAuth authentication (--auth) or a public --username."
                )
            return "me"
        return quote(cleaned, safe="")

    def fetch_movie_history(self, username: str = "me") -> list[WatchEntry]:
        """Fetch complete movie watch history (all pages, including rewatches)."""
        user_seg = self._user_path_segment(username)
        raw_items = self.get_paginated(
            f"/users/{user_seg}/history/movies",
            context_username=username,
        )
        entries: list[WatchEntry] = []
        for item in raw_items:
            movie = Movie.from_trakt_movie(item.get("movie"))
            if movie is None:
                continue
            raw_id = item.get("id")
            entry_id = int(raw_id) if isinstance(raw_id, int) else None
            entries.append(
                WatchEntry(
                    movie=movie,
                    watched_at=item.get("watched_at"),
                    entry_id=entry_id,
                    action=item.get("action"),
                )
            )
        return entries

    def fetch_movie_ratings(self, username: str = "me") -> list[RatingEntry]:
        """Fetch all movie ratings (1-10 scale, all pages)."""
        user_seg = self._user_path_segment(username)
        raw_items = self.get_paginated(
            f"/users/{user_seg}/ratings/movies",
            context_username=username,
        )
        entries: list[RatingEntry] = []
        for item in raw_items:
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
                        rated_at=item.get("rated_at"),
                    )
                )
        return entries

    def fetch_watchlist_movies(self, username: str = "me") -> list[WatchlistEntry]:
        """Fetch all watchlist movies (all pages)."""
        user_seg = self._user_path_segment(username)
        raw_items = self.get_paginated(
            f"/users/{user_seg}/watchlist/movies",
            context_username=username,
        )
        entries: list[WatchlistEntry] = []
        for item in raw_items:
            movie = Movie.from_trakt_movie(item.get("movie"))
            if movie is None:
                continue
            entries.append(
                WatchlistEntry(
                    movie=movie,
                    listed_at=item.get("listed_at"),
                    notes=item.get("notes"),
                )
            )
        return entries

    def fetch_custom_lists(self, username: str = "me") -> list[CustomList]:
        """Fetch all custom lists and their movie items (all pages)."""
        user_seg = self._user_path_segment(username)
        lists_meta = self.get_paginated(
            f"/users/{user_seg}/lists",
            context_username=username,
        )
        custom_lists: list[CustomList] = []

        for lst in lists_meta:
            name = str(lst.get("name") or "").strip()
            ids = lst.get("ids") if isinstance(lst.get("ids"), dict) else {}
            slug = str(ids.get("slug") or "").strip()
            list_id = str(ids.get("trakt") or slug).strip()
            if not list_id:
                continue
            if not slug:
                slug = name or list_id

            raw_items = self.get_paginated(
                f"/users/{user_seg}/lists/{quote(list_id, safe='')}/items/movies",
                context_username=username,
            )
            movie_items: list[WatchlistEntry] = []
            for item in raw_items:
                movie = Movie.from_trakt_movie(item.get("movie"))
                if movie is None:
                    continue
                movie_items.append(
                    WatchlistEntry(
                        movie=movie,
                        listed_at=item.get("listed_at"),
                        notes=item.get("notes"),
                    )
                )

            if movie_items:
                custom_lists.append(
                    CustomList(
                        name=name or slug,
                        slug=slug,
                        description=str(lst.get("description") or ""),
                        items=movie_items,
                    )
                )

        return custom_lists

    def fetch_bundle(
        self,
        username: str = "me",
        *,
        include_watchlist: bool = True,
        include_lists: bool = True,
    ) -> ExportBundle:
        """Fetch history, ratings, and optionally watchlist and custom lists."""
        watches = self.fetch_movie_history(username)
        ratings = self.fetch_movie_ratings(username)
        watchlist = self.fetch_watchlist_movies(username) if include_watchlist else []
        lists = self.fetch_custom_lists(username) if include_lists else []
        return ExportBundle(
            watches=watches,
            ratings=ratings,
            watchlist=watchlist,
            lists=lists,
            source=f"trakt-api:{username}",
        )
