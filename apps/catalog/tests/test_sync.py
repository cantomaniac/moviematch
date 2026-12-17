"""Copying TMDB data into the catalog: genres, movies, availability."""

from decimal import Decimal

import httpx
import pytest

from apps.catalog import services, tasks
from apps.catalog.models import Genre, Movie, MovieAvailability, Provider
from apps.catalog.tests.factories import make_provider
from apps.catalog.tmdb import TMDBUnavailable
from apps.catalog.tmdb.schemas import TMDBMovie
from config.celery import app as celery_app

pytestmark = pytest.mark.django_db


@pytest.fixture
def inception(tmdb_json):
    return tmdb_json("movie_details")


def availability_rows(movie):
    return sorted(movie.availability.values_list("provider__name", "country", "kind"))


# Genres


def test_sync_genres_creates_then_updates(tmdb, tmdb_api, tmdb_json):
    route = tmdb_api.get("/genre/movie/list")
    route.respond(json=tmdb_json("genres"))

    first = services.sync_genres(tmdb)

    assert first.as_dict() == {"created": 3, "updated": 0, "failed": 0}
    assert sorted(Genre.objects.values_list("tmdb_id", "name")) == [
        (18, "Drama"),
        (28, "Action"),
        (878, "Science Fiction"),
    ]

    renamed = {"genres": [{"id": 878, "name": "Sci-Fi"}, {"id": 99, "name": "Doc"}]}
    route.respond(json=renamed)

    second = services.sync_genres(tmdb)

    assert second.as_dict() == {"created": 1, "updated": 1, "failed": 0}
    assert Genre.objects.get(tmdb_id=878).name == "Sci-Fi"
    assert Genre.objects.count() == 4  # genres TMDB stops listing are kept


# One movie


def test_upsert_movie_saves_fields_genres_and_availability(inception):
    created = services.upsert_movie(TMDBMovie.from_api(inception), ["PL"])

    assert created is True
    movie = Movie.objects.get(tmdb_id=27205)
    assert movie.title == "Inception"
    assert movie.runtime == 148
    assert movie.vote_average == Decimal("8.4")  # 8.369 rounded to our column
    assert movie.backdrop_path == ""
    assert sorted(movie.genres.values_list("name", flat=True)) == [
        "Action",
        "Science Fiction",
    ]
    assert availability_rows(movie) == [
        ("Apple TV", "PL", "buy"),
        ("Apple TV", "PL", "rent"),
        ("Netflix", "PL", "flatrate"),
    ]
    # Apple TV appears twice (rent and buy) but is one provider.
    assert Provider.objects.count() == 2


def test_upsert_movie_keeps_only_supported_countries(inception):
    services.upsert_movie(TMDBMovie.from_api(inception), ["DE", "US"])

    movie = Movie.objects.get()
    assert availability_rows(movie) == [("Pluto TV", "DE", "ads")]


def test_upsert_movie_twice_changes_nothing(inception):
    data = TMDBMovie.from_api(inception)
    services.upsert_movie(data, ["PL", "DE"])
    before = (
        list(Movie.objects.values_list("tmdb_id", "title")),
        availability_rows(Movie.objects.get()),
        Genre.objects.count(),
        Provider.objects.count(),
    )

    created = services.upsert_movie(data, ["PL", "DE"])

    assert created is False
    after = (
        list(Movie.objects.values_list("tmdb_id", "title")),
        availability_rows(Movie.objects.get()),
        Genre.objects.count(),
        Provider.objects.count(),
    )
    assert after == before


def test_upsert_movie_replaces_changed_data(inception):
    services.upsert_movie(TMDBMovie.from_api(inception), ["PL"])
    pl = inception["watch/providers"]["results"]["PL"]
    del pl["flatrate"]  # left Netflix
    inception |= {"title": "Inception (2010)", "genres": [{"id": 18, "name": "Drama"}]}

    services.upsert_movie(TMDBMovie.from_api(inception), ["PL"])

    movie = Movie.objects.get()
    assert movie.title == "Inception (2010)"
    assert list(movie.genres.values_list("name", flat=True)) == ["Drama"]
    assert availability_rows(movie) == [
        ("Apple TV", "PL", "buy"),
        ("Apple TV", "PL", "rent"),
    ]
    assert Provider.objects.filter(name="Netflix").exists()  # provider itself stays


def test_upsert_movie_keeps_provider_priority_from_provider_sync(inception):
    make_provider("Old name", tmdb_id=8, display_priority=1)

    services.upsert_movie(TMDBMovie.from_api(inception), ["PL"])

    netflix = Provider.objects.get(tmdb_id=8)
    assert netflix.name == "Netflix"  # names and logos follow TMDB
    assert netflix.display_priority == 1  # per-country priority isn't overwritten


def test_upsert_movie_clamps_out_of_range_votes(inception):
    inception["vote_average"] = 10.04
    services.upsert_movie(TMDBMovie.from_api(inception), [])

    assert Movie.objects.get().vote_average == Decimal("10.0")


# Batches


def test_refresh_movies_reports_created_and_updated(tmdb, tmdb_api, inception):
    tmdb_api.get("/movie/27205").respond(json=inception)
    tmdb_api.get("/movie/122906").respond(
        json=inception | {"id": 122906, "title": "About Time"}
    )

    first = services.refresh_movies([27205, 122906], tmdb, ["PL"])
    second = services.refresh_movies([27205], tmdb, ["PL"])

    assert first.as_dict() == {"created": 2, "updated": 0, "failed": 0}
    assert second.as_dict() == {"created": 0, "updated": 1, "failed": 0}
    assert Movie.objects.count() == 2


def test_refresh_movies_skips_bad_movies_and_continues(tmdb, tmdb_api, inception):
    tmdb_api.get("/movie/1").respond(404)
    tmdb_api.get("/movie/2").respond(json={"id": 2})  # missing title
    tmdb_api.get("/movie/27205").respond(json=inception)

    stats = services.refresh_movies([1, 2, 27205], tmdb, ["PL"])

    assert stats.as_dict() == {"created": 1, "updated": 0, "failed": 2}
    assert list(Movie.objects.values_list("tmdb_id", flat=True)) == [27205]


def test_refresh_movies_stops_when_tmdb_is_down(tmdb, tmdb_api, inception):
    tmdb_api.get("/movie/27205").respond(json=inception)
    tmdb_api.get("/movie/2").respond(503)

    with pytest.raises(TMDBUnavailable):
        services.refresh_movies([27205, 2, 3], tmdb, ["PL"])

    # Movies saved before the outage stay saved; each has its own transaction.
    assert Movie.objects.filter(tmdb_id=27205).exists()


def test_refresh_movies_uses_supported_countries_by_default(
    settings, tmdb, tmdb_api, inception
):
    settings.SUPPORTED_COUNTRIES = ["DE"]
    tmdb_api.get("/movie/27205").respond(json=inception)

    services.refresh_movies([27205], tmdb)

    assert set(MovieAvailability.objects.values_list("country", flat=True)) == {"DE"}


def test_stats_add_up():
    total = services.SyncStats(1, 2, 3) + services.SyncStats(10, 20, 30)

    assert total.as_dict() == {"created": 11, "updated": 22, "failed": 33}


# Celery tasks


@pytest.fixture
def tmdb_settings(settings):
    settings.TMDB_API_TOKEN = "test-token"
    settings.SUPPORTED_COUNTRIES = ["PL"]


@pytest.mark.usefixtures("tmdb_settings")
def test_refresh_movie_batch_task(tmdb_api, inception):
    tmdb_api.get("/movie/27205").respond(json=inception)

    result = tasks.refresh_movie_batch.apply(args=[[27205]]).get()

    assert result == {"created": 1, "updated": 0, "failed": 0}
    assert Movie.objects.filter(tmdb_id=27205).exists()


@pytest.mark.usefixtures("tmdb_settings")
def test_sync_genres_task(tmdb_api, tmdb_json):
    tmdb_api.get("/genre/movie/list").respond(json=tmdb_json("genres"))

    result = tasks.sync_genres.apply().get()

    assert result == {"created": 3, "updated": 0, "failed": 0}


@pytest.mark.parametrize("task", [tasks.sync_genres, tasks.refresh_movie_batch])
def test_tasks_retry_later_when_tmdb_is_down(task):
    assert task.autoretry_for == (TMDBUnavailable,)
    assert task.max_retries == 3


@pytest.mark.parametrize("name", ["catalog.sync_genres", "catalog.refresh_movie_batch"])
def test_tasks_run_on_the_sync_queue(name):
    route = celery_app.amqp.router.route({}, name)

    assert route["queue"].name == "sync"


@pytest.mark.usefixtures("tmdb_settings")
def test_task_does_not_leak_connections(tmdb_api, inception, monkeypatch):
    closed = []
    monkeypatch.setattr(httpx.Client, "close", lambda self: closed.append(self))
    tmdb_api.get("/movie/27205").respond(json=inception)

    tasks.refresh_movie_batch.apply(args=[[27205]]).get()

    assert len(closed) == 1
