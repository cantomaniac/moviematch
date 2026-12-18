"""The catalog runs a fixed number of queries, however many rows it returns.

A serializer that touches a relation per row (movie.genres, row.provider)
without prefetching makes one extra query per movie: the N+1 problem. Tests
with one movie can't see it, so these compare 1 row with 50.
"""

import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.catalog.models import MovieAvailability
from apps.catalog.tests.factories import (
    make_availability,
    make_genre,
    make_movie,
    make_provider,
)

pytestmark = pytest.mark.django_db

MOVIES_URL = reverse("catalog:movie-list")
Kind = MovieAvailability.Kind


@pytest.fixture(autouse=True)
def country(settings):
    settings.DEFAULT_COUNTRY = "PL"


@pytest.fixture
def auth_client(api_client, user):
    api_client.force_authenticate(user)  # no user lookup: only catalog queries
    return api_client


@pytest.fixture
def catalog():
    """Builds `n` movies, each with 3 genres and 2 streaming services in PL."""
    genres = [make_genre(name) for name in ("Comedy", "Drama", "Romance")]
    providers = [make_provider(name) for name in ("Netflix", "Max")]

    def build(n):
        movies = [
            make_movie(
                f"Movie {i}",
                popularity=n - i,
                release_date=datetime.date(2010, 1, 1),
                runtime=100,
                vote_average="7.0",
            )
            for i in range(n)
        ]
        for movie in movies:
            movie.genres.set(genres)
            for provider in providers:
                make_availability(movie, provider, "PL", Kind.FLATRATE)
        return movies

    return build


def count_queries(client, url, params=None):
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, params)
    assert response.status_code == 200, response.data
    return len(queries), response


# count + one page of movies + their genres (one prefetch for the whole page)
LIST_QUERIES = 3

LIST_PARAMS = [
    pytest.param({}, id="plain"),
    pytest.param({"genre": "GENRE", "provider": "PROVIDER"}, id="genre+provider"),
    pytest.param(
        {
            "search": "movie",
            "year_max": 2100,
            "min_rating": 0,
            "max_runtime": 999,
            "ordering": "-rating",
        },
        id="search+filters+ordering",
    ),
]


def resolve(params, movie):
    """Fill the GENRE/PROVIDER placeholders with real IDs."""
    ids = {
        "GENRE": movie.genres.first().pk,
        "PROVIDER": movie.availability.first().provider_id,
    }
    return {key: ids.get(value, value) for key, value in params.items()}


@pytest.mark.parametrize("params", LIST_PARAMS)
def test_movie_list_queries_dont_grow_with_rows(auth_client, catalog, params):
    (first,) = catalog(1)
    one, response = count_queries(
        auth_client, MOVIES_URL, {**resolve(params, first), "page_size": 50}
    )
    assert response.data["count"] == 1

    catalog(49)
    fifty, response = count_queries(
        auth_client, MOVIES_URL, {**resolve(params, first), "page_size": 50}
    )

    assert response.data["count"] == 50  # every filter kept every movie
    assert one == fifty == LIST_QUERIES


def test_movie_list_page_with_50_movies_shows_all_genres(auth_client, catalog):
    catalog(50)

    _, response = count_queries(auth_client, MOVIES_URL, {"page_size": 50})

    assert len(response.data["results"]) == 50
    assert all(
        movie["genres"] == ["Comedy", "Drama", "Romance"]
        for movie in response.data["results"]
    )


# movie + its genres + its availability with providers joined in
DETAIL_QUERIES = 3


def test_movie_detail_queries_dont_grow_with_availability(auth_client):
    few = make_movie("Few")
    make_availability(few, make_provider("Only one"), "PL")
    many = make_movie("Many")
    many.genres.set([make_genre(f"Genre {i}") for i in range(10)])
    for i in range(30):
        make_availability(many, make_provider(f"Service {i}"), "PL", Kind.RENT)

    queries_few, _ = count_queries(
        auth_client, reverse("catalog:movie-detail", args=[few.pk])
    )
    queries_many, response = count_queries(
        auth_client, reverse("catalog:movie-detail", args=[many.pk])
    )

    assert len(response.data["available_on"]) == 30
    assert len(response.data["genres"]) == 10
    assert queries_few == queries_many == DETAIL_QUERIES
