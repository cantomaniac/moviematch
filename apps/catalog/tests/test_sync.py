"""Copying TMDB data into the catalog: genres, movies, availability."""

from decimal import Decimal

import httpx
import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext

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


def test_upsert_movie_leaves_existing_genres_and_providers_alone(inception):
    # Updating shared rows from parallel movie batches caused deadlocks, so a
    # movie sync only adds missing ones; the list syncs keep them fresh.
    make_provider("Old name", tmdb_id=8, display_priority=1)
    Genre.objects.create(tmdb_id=28, name="Old action")

    services.upsert_movie(TMDBMovie.from_api(inception), ["PL"])

    netflix = Provider.objects.get(tmdb_id=8)
    assert (netflix.name, netflix.display_priority) == ("Old name", 1)
    assert Genre.objects.get(tmdb_id=28).name == "Old action"
    # ...but the movie is still linked to them, and missing ones were added.
    movie = Movie.objects.get()
    assert movie.availability.filter(provider=netflix).exists()
    assert Genre.objects.filter(tmdb_id=878).exists()


def shared_row_inserts(inception):
    """The SQL upsert_movie sends to insert genres and providers."""
    with CaptureQueriesContext(connection) as queries:
        services.upsert_movie(TMDBMovie.from_api(inception), ["PL"])
    tables = ('INSERT INTO "catalog_genre"', 'INSERT INTO "catalog_provider"')
    return [q["sql"] for q in queries.captured_queries if q["sql"].startswith(tables)]


def test_upsert_movie_does_not_lock_shared_rows(inception):
    """Regression test for the import deadlock: no ON CONFLICT DO UPDATE."""
    inserts = shared_row_inserts(inception)

    assert len(inserts) == 2
    assert all("ON CONFLICT DO NOTHING" in sql for sql in inserts)


def test_shared_rows_are_inserted_in_id_order(inception, monkeypatch):
    """Same lock order in every transaction, so concurrent inserts can't deadlock."""
    inserted = {}
    for model in (Genre, Provider):
        original = model.objects.bulk_create

        def record(rows, *args, _model=model, _original=original, **kwargs):
            inserted[_model] = [row.tmdb_id for row in rows]
            return _original(rows, *args, **kwargs)

        monkeypatch.setattr(model.objects, "bulk_create", record)
    # TMDB lists Netflix (8) before Apple TV (2), Science Fiction (878) last.
    inception["genres"].reverse()

    services.upsert_movie(TMDBMovie.from_api(inception), ["PL"])

    assert inserted[Provider] == [2, 8]
    assert inserted[Genre] == [28, 878]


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


ALL_TASKS = [tasks.sync_genres, tasks.sync_providers, tasks.refresh_movie_batch]


@pytest.mark.parametrize("task", ALL_TASKS)
def test_tasks_retry_later_when_tmdb_or_the_database_fails(task):
    assert task.autoretry_for == (TMDBUnavailable, OperationalError)
    assert task.max_retries == 3


@pytest.mark.parametrize("name", [task.name for task in ALL_TASKS])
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


# Providers


def test_sync_providers_keeps_the_best_rank_across_countries(tmdb, tmdb_api, tmdb_json):
    # The same list for both countries; display_priorities ranks them per
    # country: Netflix is 1st in PL and 2nd in DE, Prime 4th in PL, 1st in DE.
    route = tmdb_api.get("/watch/providers/movie").respond(
        json=tmdb_json("providers_pl")
    )

    stats = services.sync_providers(tmdb, ["PL", "DE"])

    regions = [call.request.url.params["watch_region"] for call in route.calls]
    assert regions == ["PL", "DE"]
    assert stats.as_dict() == {"created": 2, "updated": 0, "failed": 0}
    assert dict(Provider.objects.values_list("name", "display_priority")) == {
        "Netflix": 1,
        "Amazon Prime Video": 1,
    }


def test_sync_providers_adds_providers_only_one_country_has(tmdb, tmdb_api):
    only_de = {
        "provider_id": 337,
        "provider_name": "Disney Plus",
        "logo_path": "/disney.jpg",
        "display_priority": 9,
        "display_priorities": {"DE": 5},
    }
    tmdb_api.get("/watch/providers/movie", params={"watch_region": "PL"}).respond(
        json={"results": []}
    )
    tmdb_api.get("/watch/providers/movie", params={"watch_region": "DE"}).respond(
        json={"results": [only_de]}
    )

    services.sync_providers(tmdb, ["PL", "DE"])

    disney = Provider.objects.get(tmdb_id=337)
    assert (disney.name, disney.logo_path, disney.display_priority) == (
        "Disney Plus",
        "/disney.jpg",
        5,
    )


def test_sync_providers_updates_existing_rows(tmdb, tmdb_api, tmdb_json):
    make_provider("Netflix (old)", tmdb_id=8, display_priority=50)
    tmdb_api.get("/watch/providers/movie").respond(json=tmdb_json("providers_pl"))

    stats = services.sync_providers(tmdb, ["PL"])

    assert stats.as_dict() == {"created": 1, "updated": 1, "failed": 0}
    netflix = Provider.objects.get(tmdb_id=8)
    assert (netflix.name, netflix.display_priority) == ("Netflix", 1)


def test_sync_providers_twice_changes_nothing(tmdb, tmdb_api, tmdb_json):
    tmdb_api.get("/watch/providers/movie").respond(json=tmdb_json("providers_pl"))
    services.sync_providers(tmdb, ["PL", "DE"])
    rows = Provider.objects.values_list("tmdb_id", "name", "display_priority")
    before = sorted(rows)

    stats = services.sync_providers(tmdb, ["PL", "DE"])

    assert stats.as_dict() == {"created": 0, "updated": 2, "failed": 0}
    assert sorted(rows.all()) == before


def test_movie_sync_after_provider_sync_keeps_the_rank(tmdb, tmdb_api, tmdb_json):
    tmdb_api.get("/watch/providers/movie").respond(json=tmdb_json("providers_pl"))
    services.sync_providers(tmdb, ["PL"])

    # The movie's own provider list says Netflix has global priority 3.
    services.upsert_movie(TMDBMovie.from_api(tmdb_json("movie_details")), ["PL"])

    assert Provider.objects.get(tmdb_id=8).display_priority == 1


def test_sync_providers_uses_supported_countries_by_default(
    settings, tmdb, tmdb_api, tmdb_json
):
    settings.SUPPORTED_COUNTRIES = ["GB", "UA"]
    route = tmdb_api.get("/watch/providers/movie").respond(
        json=tmdb_json("providers_pl")
    )

    services.sync_providers(tmdb)

    regions = [call.request.url.params["watch_region"] for call in route.calls]
    assert regions == ["GB", "UA"]


def test_sync_providers_saves_nothing_if_a_country_fails(tmdb, tmdb_api, tmdb_json):
    tmdb_api.get("/watch/providers/movie", params={"watch_region": "PL"}).respond(
        json=tmdb_json("providers_pl")
    )
    tmdb_api.get("/watch/providers/movie", params={"watch_region": "DE"}).respond(503)

    with pytest.raises(TMDBUnavailable):
        services.sync_providers(tmdb, ["PL", "DE"])

    # Ranks are computed from all countries together, so a partial result
    # would be wrong: nothing is written, and the task retries later.
    assert not Provider.objects.exists()


@pytest.mark.usefixtures("tmdb_settings")
def test_sync_providers_task(tmdb_api, tmdb_json):
    tmdb_api.get("/watch/providers/movie").respond(json=tmdb_json("providers_pl"))

    result = tasks.sync_providers.apply().get()

    assert result == {"created": 2, "updated": 0, "failed": 0}
