"""A small, typed client for the parts of TMDB API v3 that MovieMatch uses.

Network errors, 429 and 5xx are retried with exponential backoff and jitter
(at most 5 attempts); for 429 TMDB's Retry-After header decides the wait.
Every method returns dataclasses from `schemas.py` and raises only
`TMDBError` subclasses.
"""

import datetime
import time
from collections.abc import Callable
from types import TracebackType
from typing import Any, Self

import httpx
import structlog
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_random_exponential,
)

from apps.catalog.tmdb.exceptions import (
    TMDBAuthError,
    TMDBError,
    TMDBNotFound,
    TMDBResponseError,
    TMDBUnavailable,
)
from apps.catalog.tmdb.schemas import (
    JSON,
    TMDBGenre,
    TMDBMovie,
    TMDBMovieSummary,
    TMDBPage,
    TMDBProviderList,
)

logger = structlog.get_logger(__name__)

TIMEOUT = httpx.Timeout(10.0, connect=3.0)
MAX_ATTEMPTS = 5
MAX_RETRY_AFTER = 60.0  # seconds; never trust a server to park a worker longer
_backoff = wait_random_exponential(multiplier=0.5, max=30)


class _RetryableResponse(Exception):
    """A 429 or 5xx: worth another try. Internal to the client."""

    def __init__(self, response: httpx.Response) -> None:
        super().__init__(f"TMDB returned {response.status_code}")
        self.status_code = response.status_code
        self.retry_after = _parse_retry_after(response.headers.get("Retry-After"))


def _parse_retry_after(value: str | None) -> float | None:
    # TMDB sends seconds; the HTTP-date form isn't worth supporting here.
    try:
        return min(max(float(value), 0.0), MAX_RETRY_AFTER) if value else None
    except ValueError:
        return None


def _wait(state: RetryCallState) -> float:
    """Use Retry-After when TMDB gives one, otherwise exponential backoff."""
    error = state.outcome.exception() if state.outcome else None
    if isinstance(error, _RetryableResponse) and error.retry_after is not None:
        return error.retry_after
    return _backoff(state)


def _log_retry(state: RetryCallState) -> None:
    error = state.outcome.exception() if state.outcome else None
    logger.warning(
        "tmdb_retry",
        path=state.kwargs.get("path"),
        attempt=state.attempt_number,
        error=str(error),
        wait=round(state.next_action.sleep, 2) if state.next_action else None,
    )


class TMDBClient:
    """Use as a context manager so the connection pool is closed:

    with TMDBClient() as tmdb:
        movie = tmdb.movie_details(27205)
    """

    def __init__(
        self,
        token: str | None = None,
        *,
        base_url: str | None = None,
        timeout: httpx.Timeout = TIMEOUT,
        max_attempts: int = MAX_ATTEMPTS,
        sleep: Callable[[float], None] = time.sleep,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        token = token or settings.TMDB_API_TOKEN
        if not token:
            raise ImproperlyConfigured("TMDB_API_TOKEN is not set.")
        self._http = httpx.Client(
            base_url=base_url or settings.TMDB_BASE_URL,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            },
            timeout=timeout,
            transport=transport,
        )
        self._retrying = Retrying(
            retry=retry_if_exception_type((httpx.TransportError, _RetryableResponse)),
            stop=stop_after_attempt(max_attempts),
            wait=_wait,
            sleep=sleep,
            before_sleep=_log_retry,
            reraise=True,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # Endpoints

    def genres(self) -> list[TMDBGenre]:
        data = self._get("/genre/movie/list")
        return self._parse(lambda: [TMDBGenre.from_api(g) for g in data["genres"]])

    def discover_movies(
        self, page: int = 1, sort_by: str = "popularity.desc"
    ) -> TMDBPage[TMDBMovieSummary]:
        data = self._get(
            "/discover/movie",
            params={
                "page": page,
                "sort_by": sort_by,
                "include_adult": "false",
                "include_video": "false",
            },
        )
        return self._parse(lambda: TMDBPage.from_api(data, TMDBMovieSummary.from_api))

    def movie_details(self, tmdb_id: int) -> TMDBMovie:
        # Details and watch providers in one request instead of two.
        data = self._get(
            f"/movie/{tmdb_id}", params={"append_to_response": "watch/providers"}
        )
        return self._parse(lambda: TMDBMovie.from_api(data))

    def changes(
        self, start_date: datetime.date, end_date: datetime.date, page: int = 1
    ) -> TMDBPage[int]:
        """IDs of movies changed in the window (TMDB allows at most 14 days)."""
        data = self._get(
            "/movie/changes",
            params={
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "page": page,
            },
        )
        return self._parse(lambda: TMDBPage.from_api(data, lambda item: item["id"]))

    def providers(self, country: str) -> TMDBProviderList:
        data = self._get("/watch/providers/movie", params={"watch_region": country})
        return self._parse(lambda: TMDBProviderList.from_api(data, country))

    # Plumbing

    def _get(self, path: str, params: dict[str, Any] | None = None) -> JSON:
        try:
            return self._retrying(self._request, path=path, params=params)
        except (httpx.TransportError, _RetryableResponse) as error:
            raise TMDBUnavailable(f"GET {path} failed: {error}") from error

    def _request(self, *, path: str, params: dict[str, Any] | None) -> JSON:
        response = self._http.get(path, params=params)
        status = response.status_code
        if status == 429 or status >= 500:
            raise _RetryableResponse(response)
        if status == 401:
            raise TMDBAuthError("TMDB rejected the API token.")
        if status == 404:
            raise TMDBNotFound(f"GET {path}: not found on TMDB.")
        if status >= 400:
            raise TMDBError(f"GET {path} returned {status}.")
        try:
            data = response.json()
        except ValueError as error:
            raise TMDBResponseError(f"GET {path}: response is not JSON.") from error
        if not isinstance(data, dict):
            raise TMDBResponseError(f"GET {path}: expected a JSON object.")
        return data

    @staticmethod
    def _parse[T](build: Callable[[], T]) -> T:
        """Turn a missing or mistyped field into TMDBResponseError."""
        try:
            return build()
        except (KeyError, TypeError, ValueError) as error:
            raise TMDBResponseError(f"Unexpected TMDB response: {error!r}") from error
