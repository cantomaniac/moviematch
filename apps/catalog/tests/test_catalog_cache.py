"""GET /genres/ and /providers/ are cached for 24h and refreshed by syncs."""

import pickle

import pytest
from django.core.cache import cache
from django.urls import reverse

from apps.catalog import cache as catalog_cache
from apps.catalog import services
from apps.catalog.models import SyncRun
from apps.catalog.tests.factories import (
    make_availability,
    make_genre,
    make_movie,
    make_provider,
)

pytestmark = pytest.mark.django_db

GENRES_URL = reverse("catalog:genre-list")
PROVIDERS_URL = reverse("catalog:provider-list")


@pytest.fixture(autouse=True)
def countries(settings):
    settings.SUPPORTED_COUNTRIES = ["PL", "US"]
    settings.DEFAULT_COUNTRY = "PL"


@pytest.fixture
def auth_client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


def names(response):
    assert response.status_code == 200, response.data
    return [row["name"] for row in response.data]


# Genres


def test_second_genre_request_skips_the_database(
    auth_client, django_assert_num_queries
):
    make_genre("Drama")
    auth_client.get(GENRES_URL)  # fills the cache

    # force_authenticate skips the user lookup, so a hit needs no queries.
    with django_assert_num_queries(0):
        response = auth_client.get(GENRES_URL)

    assert names(response) == ["Drama"]


def test_genres_are_cached_under_the_key_syncs_clear(auth_client):
    drama = make_genre("Drama")

    auth_client.get(GENRES_URL)

    assert cache.get(catalog_cache.GENRES_KEY) == [{"id": drama.pk, "name": "Drama"}]


def test_cached_value_is_plain_data_that_pickles(auth_client):
    make_genre("Drama")
    auth_client.get(GENRES_URL)

    value = cache.get(catalog_cache.GENRES_KEY)

    assert type(value) is list
    assert all(type(row) is dict for row in value)
    # What the Redis backend does. Safe: it loads what it just dumped.
    assert pickle.loads(pickle.dumps(value)) == value  # noqa: S301


def test_a_sync_refreshes_the_cached_genres(
    auth_client, django_capture_on_commit_callbacks
):
    make_genre("Drama")
    auth_client.get(GENRES_URL)
    make_genre("Western")  # cached list doesn't know yet

    assert names(auth_client.get(GENRES_URL)) == ["Drama"]

    with (
        django_capture_on_commit_callbacks(execute=True),
        services.track_sync(SyncRun.Kind.GENRES),
    ):
        pass

    assert names(auth_client.get(GENRES_URL)) == ["Drama", "Western"]


# Providers


def test_second_provider_request_skips_the_database(
    auth_client, django_assert_num_queries
):
    make_availability(make_movie(), make_provider("Netflix"), "PL")
    auth_client.get(PROVIDERS_URL)

    with django_assert_num_queries(0):
        response = auth_client.get(PROVIDERS_URL)

    assert names(response) == ["Netflix"]


def test_each_country_has_its_own_cache_entry(auth_client):
    movie = make_movie()
    make_availability(movie, make_provider("Netflix"), "PL")
    make_availability(movie, make_provider("Hulu"), "US")

    assert names(auth_client.get(PROVIDERS_URL)) == ["Netflix"]  # profile: PL
    assert names(auth_client.get(PROVIDERS_URL, {"country": "us"})) == ["Hulu"]
    assert set(cache.get_many(["providers:PL", "providers:US"])) == {
        "providers:PL",
        "providers:US",
    }


def test_a_sync_refreshes_the_cached_providers(
    auth_client, django_capture_on_commit_callbacks
):
    movie = make_movie()
    make_availability(movie, make_provider("Netflix", display_priority=1), "PL")
    auth_client.get(PROVIDERS_URL)
    make_availability(movie, make_provider("Max", display_priority=2), "PL")

    assert names(auth_client.get(PROVIDERS_URL)) == ["Netflix"]

    with (
        django_capture_on_commit_callbacks(execute=True),
        services.track_sync(SyncRun.Kind.PROVIDERS),
    ):
        pass

    assert names(auth_client.get(PROVIDERS_URL)) == ["Netflix", "Max"]


def test_unsupported_countries_are_not_cached(auth_client):
    response = auth_client.get(PROVIDERS_URL, {"country": "FR"})

    assert response.status_code == 200
    assert response.data == []
    assert cache.get("providers:FR") is None


def test_bad_country_is_400_and_caches_nothing(auth_client):
    response = auth_client.get(PROVIDERS_URL, {"country": "POL"})

    assert response.status_code == 400
    assert cache.get_many(catalog_cache.list_keys()) == {}
