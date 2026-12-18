"""TMDB client: requests it sends and how responses are parsed (success paths)."""

import datetime

import httpx
import pytest
from django.core.exceptions import ImproperlyConfigured

from apps.catalog.models import AvailabilityKind
from apps.catalog.tmdb import TMDBClient


def test_requests_carry_the_bearer_token(tmdb, tmdb_api, tmdb_json):
    route = tmdb_api.get("/genre/movie/list").respond(json=tmdb_json("genres"))

    tmdb.genres()

    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer test-token"
    assert request.headers["Accept"] == "application/json"


def test_token_comes_from_settings(settings, tmdb_api, tmdb_json):
    settings.TMDB_API_TOKEN = "from-settings"
    route = tmdb_api.get("/genre/movie/list").respond(json=tmdb_json("genres"))

    with TMDBClient() as client:
        client.genres()

    assert route.calls.last.request.headers["Authorization"] == "Bearer from-settings"


def test_missing_token_is_a_configuration_error(settings):
    settings.TMDB_API_TOKEN = ""

    with pytest.raises(ImproperlyConfigured, match="TMDB_API_TOKEN"):
        TMDBClient()


def test_genres(tmdb, tmdb_api, tmdb_json):
    tmdb_api.get("/genre/movie/list").respond(json=tmdb_json("genres"))

    genres = tmdb.genres()

    assert [(g.id, g.name) for g in genres] == [
        (28, "Action"),
        (18, "Drama"),
        (878, "Science Fiction"),
    ]


def test_discover_movies(tmdb, tmdb_api, tmdb_json):
    route = tmdb_api.get("/discover/movie").respond(json=tmdb_json("discover"))

    page = tmdb.discover_movies(page=2, sort_by="vote_count.desc")

    params = route.calls.last.request.url.params
    assert params["page"] == "2"
    assert params["sort_by"] == "vote_count.desc"
    assert params["include_adult"] == "false"
    assert [m.id for m in page.results] == [27205, 122906]
    assert page.results[0].title == "Inception"
    assert (page.page, page.total_pages, page.has_next) == (1, 500, True)


def test_movie_details_fetches_providers_in_the_same_request(tmdb, tmdb_api, tmdb_json):
    route = tmdb_api.get("/movie/27205").respond(json=tmdb_json("movie_details"))

    tmdb.movie_details(27205)

    assert route.call_count == 1
    params = route.calls.last.request.url.params
    assert params["append_to_response"] == "watch/providers"


def test_movie_details_parses_fields(tmdb, tmdb_api, tmdb_json):
    tmdb_api.get("/movie/27205").respond(json=tmdb_json("movie_details"))

    movie = tmdb.movie_details(27205)

    assert movie.id == 27205
    assert movie.title == "Inception"
    assert movie.release_date == datetime.date(2010, 7, 15)
    assert movie.runtime == 148
    assert movie.vote_average == 8.369
    assert movie.poster_path == "/poster.jpg"
    assert movie.backdrop_path == ""  # null on TMDB
    assert [g.name for g in movie.genres] == ["Action", "Science Fiction"]


def test_movie_details_parses_availability_per_country(tmdb, tmdb_api, tmdb_json):
    tmdb_api.get("/movie/27205").respond(json=tmdb_json("movie_details"))

    movie = tmdb.movie_details(27205)

    assert sorted(movie.availability) == ["DE", "PL"]
    assert [(a.provider.name, a.kind) for a in movie.availability["PL"]] == [
        ("Netflix", AvailabilityKind.FLATRATE),
        ("Apple TV", AvailabilityKind.RENT),
        ("Apple TV", AvailabilityKind.BUY),
    ]
    (pluto,) = movie.availability["DE"]
    assert pluto.kind == AvailabilityKind.ADS
    assert pluto.provider.logo_path == ""  # null on TMDB


def test_movie_details_normalises_unknown_values(tmdb, tmdb_api, tmdb_json):
    data = tmdb_json("movie_details") | {"release_date": "", "runtime": 0}
    del data["watch/providers"]
    tmdb_api.get("/movie/27205").respond(json=data)

    movie = tmdb.movie_details(27205)

    assert movie.release_date is None
    assert movie.runtime is None
    assert movie.availability == {}


def test_changes(tmdb, tmdb_api, tmdb_json):
    route = tmdb_api.get("/movie/changes").respond(json=tmdb_json("changes"))

    page = tmdb.changes(datetime.date(2026, 12, 1), datetime.date(2026, 12, 2))

    params = route.calls.last.request.url.params
    assert (params["start_date"], params["end_date"]) == ("2026-12-01", "2026-12-02")
    assert page.results == (27205, 122906)
    assert page.has_next


def test_providers_use_the_country_specific_priority(tmdb, tmdb_api, tmdb_json):
    route = tmdb_api.get("/watch/providers/movie").respond(
        json=tmdb_json("providers_pl")
    )

    result = tmdb.providers("PL")

    assert route.calls.last.request.url.params["watch_region"] == "PL"
    assert result.country == "PL"
    netflix, prime = result.providers
    assert (netflix.name, netflix.display_priority) == ("Netflix", 1)
    # No PL entry in display_priorities: fall back to the global one.
    assert (prime.name, prime.display_priority) == ("Amazon Prime Video", 4)


def test_schemas_are_immutable(tmdb, tmdb_api, tmdb_json):
    tmdb_api.get("/movie/27205").respond(json=tmdb_json("movie_details"))
    movie = tmdb.movie_details(27205)

    with pytest.raises(AttributeError):
        movie.title = "Changed"


def test_client_closes_its_connection_pool():
    client = TMDBClient(
        "t", transport=httpx.MockTransport(lambda r: httpx.Response(200))
    )
    with client:
        pass

    assert client._http.is_closed
