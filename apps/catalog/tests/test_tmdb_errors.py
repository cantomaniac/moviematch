"""TMDB client: retries, rate limits and failures.

The `tmdb` fixture records waits in `sleeps` instead of sleeping, so these run
instantly and can assert exactly how long the client would have waited.
"""

import httpx
import pytest
import structlog

from apps.catalog.tmdb import (
    TMDBAuthError,
    TMDBError,
    TMDBNotFound,
    TMDBResponseError,
    TMDBUnavailable,
)
from apps.catalog.tmdb.client import MAX_ATTEMPTS, MAX_RETRY_AFTER


def test_429_waits_for_retry_after_then_succeeds(tmdb, tmdb_api, tmdb_json, sleeps):
    route = tmdb_api.get("/genre/movie/list").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json=tmdb_json("genres")),
        ]
    )

    genres = tmdb.genres()

    assert len(genres) == 3
    assert route.call_count == 2
    assert sleeps == [7.0]


def test_429_retry_after_is_capped(tmdb, tmdb_api, tmdb_json, sleeps):
    tmdb_api.get("/genre/movie/list").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "3600"}),
            httpx.Response(200, json=tmdb_json("genres")),
        ]
    )

    tmdb.genres()

    assert sleeps == [MAX_RETRY_AFTER]


@pytest.mark.parametrize("header", [{}, {"Retry-After": "soon"}])
def test_429_without_usable_retry_after_uses_backoff(
    tmdb, tmdb_api, tmdb_json, sleeps, header
):
    tmdb_api.get("/genre/movie/list").mock(
        side_effect=[
            httpx.Response(429, headers=header),
            httpx.Response(200, json=tmdb_json("genres")),
        ]
    )

    tmdb.genres()

    (wait,) = sleeps
    assert 0 <= wait <= 30  # random exponential backoff, capped at 30s


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_5xx_is_retried_then_succeeds(tmdb, tmdb_api, tmdb_json, sleeps, status):
    route = tmdb_api.get("/movie/27205").mock(
        side_effect=[
            httpx.Response(status),
            httpx.Response(status),
            httpx.Response(200, json=tmdb_json("movie_details")),
        ]
    )

    movie = tmdb.movie_details(27205)

    assert movie.title == "Inception"
    assert route.call_count == 3
    assert len(sleeps) == 2


def test_backoff_stays_within_exponential_bounds(tmdb, tmdb_api, sleeps):
    tmdb_api.get("/genre/movie/list").respond(503)

    with pytest.raises(TMDBUnavailable):
        tmdb.genres()

    # Full jitter: after attempt n the wait is random in [0, 0.5 * 2**(n-1)],
    # capped at 30s, so the ceiling doubles each time: 0.5, 1, 2, 4...
    assert len(sleeps) == MAX_ATTEMPTS - 1
    for attempt, wait in enumerate(sleeps, start=1):
        assert 0 <= wait <= min(0.5 * 2 ** (attempt - 1), 30)


def test_persistent_5xx_gives_up_after_max_attempts(tmdb, tmdb_api):
    route = tmdb_api.get("/genre/movie/list").respond(500)

    with pytest.raises(TMDBUnavailable, match="500"):
        tmdb.genres()

    assert route.call_count == MAX_ATTEMPTS


def test_timeout_is_retried_then_succeeds(tmdb, tmdb_api, tmdb_json):
    route = tmdb_api.get("/genre/movie/list").mock(
        side_effect=[
            httpx.ReadTimeout("read timed out"),
            httpx.Response(200, json=tmdb_json("genres")),
        ]
    )

    assert len(tmdb.genres()) == 3
    assert route.call_count == 2


@pytest.mark.parametrize(
    "error", [httpx.ConnectTimeout, httpx.ReadTimeout, httpx.ConnectError]
)
def test_network_failure_gives_up_after_max_attempts(tmdb, tmdb_api, error):
    route = tmdb_api.get("/genre/movie/list").mock(side_effect=error("boom"))

    with pytest.raises(TMDBUnavailable) as caught:
        tmdb.genres()

    assert route.call_count == MAX_ATTEMPTS
    # The original httpx error is kept for debugging (and for Sentry).
    assert isinstance(caught.value.__cause__, error)


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, TMDBAuthError), (404, TMDBNotFound), (400, TMDBError), (403, TMDBError)],
)
def test_client_errors_are_not_retried(tmdb, tmdb_api, sleeps, status, error):
    route = tmdb_api.get("/movie/1").respond(status)

    with pytest.raises(error):
        tmdb.movie_details(1)

    assert route.call_count == 1
    assert sleeps == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>Gateway</html>"),  # not JSON
        httpx.Response(200, json=["a", "list"]),  # JSON, but not an object
        httpx.Response(200, json={"id": 1}),  # required fields missing
        httpx.Response(200, json={"id": 1, "title": "X", "release_date": "soon"}),
    ],
    ids=["not-json", "not-object", "missing-fields", "bad-date"],
)
def test_malformed_responses_raise_response_error(tmdb, tmdb_api, response):
    route = tmdb_api.get("/movie/1").mock(return_value=response)

    with pytest.raises(TMDBResponseError):
        tmdb.movie_details(1)

    assert route.call_count == 1  # a bad body won't get better by retrying


def test_unknown_availability_kind_is_ignored(tmdb, tmdb_api, tmdb_json):
    data = tmdb_json("movie_details")
    data["watch/providers"]["results"]["PL"]["cinema"] = [
        {"provider_id": 9, "provider_name": "Kino", "display_priority": 1}
    ]
    tmdb_api.get("/movie/27205").respond(json=data)

    movie = tmdb.movie_details(27205)

    assert "Kino" not in {a.provider.name for a in movie.availability["PL"]}


def test_all_errors_share_one_base_class():
    for error in (TMDBAuthError, TMDBNotFound, TMDBUnavailable, TMDBResponseError):
        assert issubclass(error, TMDBError)


def test_retries_are_logged_without_the_token(tmdb, tmdb_api, tmdb_json):
    tmdb_api.get("/genre/movie/list").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(200, json=tmdb_json("genres")),
        ]
    )

    with structlog.testing.capture_logs() as logs:
        tmdb.genres()

    (entry,) = [e for e in logs if e["event"] == "tmdb_retry"]
    assert entry["path"] == "/genre/movie/list"
    assert entry["attempt"] == 1
    assert entry["wait"] == 2.0
    assert "test-token" not in repr(entry)
