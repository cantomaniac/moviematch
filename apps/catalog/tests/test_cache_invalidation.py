"""Syncs clear the cached catalog data they change, and only after commit."""

import pytest
from django.core.cache import cache
from django.db import transaction

from apps.catalog import cache as catalog_cache
from apps.catalog import services, tasks
from apps.catalog.models import SyncRun
from apps.catalog.services import SyncStats
from apps.catalog.tests.factories import make_movie
from apps.catalog.tmdb.schemas import TMDBMovie

pytestmark = pytest.mark.django_db


@pytest.fixture
def lists_cached(settings):
    settings.SUPPORTED_COUNTRIES = ["PL", "DE"]
    keys = ["genres:all", "catalog:mean_rating", "providers:PL", "providers:DE"]
    cache.set_many(dict.fromkeys(keys, "stale"))
    return keys


def cached(keys):
    return set(cache.get_many(keys))


# Keys


def test_key_names_follow_the_spec(settings):
    settings.SUPPORTED_COUNTRIES = ["PL", "US"]

    assert catalog_cache.movie_card_key(42) == "movie:42:card"
    assert catalog_cache.providers_key("PL") == "providers:PL"
    assert catalog_cache.list_keys() == [
        "genres:all",
        "catalog:mean_rating",
        "providers:PL",
        "providers:US",
    ]


def test_nothing_is_cleared_before_the_commit(django_capture_on_commit_callbacks):
    cache.set("movie:1:card", "stale")

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        catalog_cache.forget_movies([1])

    assert cache.get("movie:1:card") == "stale"  # still there until commit
    for callback in callbacks:
        callback()
    assert cache.get("movie:1:card") is None


def sync_that_fails_after_clearing():
    with transaction.atomic():
        catalog_cache.forget_movies([1])
        raise RuntimeError("the sync failed, nothing was saved")


def test_rolled_back_changes_keep_the_cache(django_capture_on_commit_callbacks):
    cache.set("movie:1:card", "still valid")

    with (
        django_capture_on_commit_callbacks(execute=True) as callbacks,
        pytest.raises(RuntimeError),
    ):
        sync_that_fails_after_clearing()

    assert callbacks == []
    assert cache.get("movie:1:card") == "still valid"


# Movie cards


def test_refreshing_a_movie_clears_only_its_card(
    tmdb_json, django_capture_on_commit_callbacks
):
    refreshed = make_movie(tmdb_id=27205)
    other = make_movie(tmdb_id=1)
    cache.set_many(
        {f"movie:{refreshed.pk}:card": "old", f"movie:{other.pk}:card": "ok"}
    )

    with django_capture_on_commit_callbacks(execute=True):
        services.upsert_movie(TMDBMovie.from_api(tmdb_json("movie_details")), ["PL"])

    assert cache.get(f"movie:{refreshed.pk}:card") is None
    assert cache.get(f"movie:{other.pk}:card") == "ok"


def test_a_new_movie_clears_nothing(tmdb_json, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        services.upsert_movie(TMDBMovie.from_api(tmdb_json("movie_details")), ["PL"])

    assert callbacks == []  # it had no card to clear


# Lists


def test_successful_run_clears_the_lists(
    lists_cached, django_capture_on_commit_callbacks
):
    with (
        django_capture_on_commit_callbacks(execute=True),
        services.track_sync(SyncRun.Kind.GENRES),
    ):
        pass

    assert cached(lists_cached) == set()


def run_that_fails_half_way():
    with services.track_sync(SyncRun.Kind.GENRES):
        raise RuntimeError("half done")


def test_failed_run_clears_the_lists_too(
    lists_cached, django_capture_on_commit_callbacks
):
    # Whatever it wrote before failing is committed, so the cache is stale.
    with (
        django_capture_on_commit_callbacks(execute=True),
        pytest.raises(RuntimeError),
    ):
        run_that_fails_half_way()

    assert cached(lists_cached) == set()


def test_lists_are_cleared_when_the_last_batch_reports(
    lists_cached, django_capture_on_commit_callbacks
):
    run = services.start_run(SyncRun.Kind.CHANGES)
    services.set_batch_total(run.pk, 2)

    with django_capture_on_commit_callbacks(execute=True):
        services.record_batch(run.pk, SyncStats(updated=20))
    assert cached(lists_cached) == set(lists_cached)  # run still going

    with django_capture_on_commit_callbacks(execute=True):
        services.record_batch(run.pk, SyncStats(updated=20))
    assert cached(lists_cached) == set()


# End to end


@pytest.mark.usefixtures("tmdb_settings", "run_batches_now")
def test_nightly_sync_clears_what_it_changed(
    tmdb_api, tmdb_json, lists_cached, django_capture_on_commit_callbacks
):
    movie = make_movie("Old title", tmdb_id=27205)
    cache.set(f"movie:{movie.pk}:card", "old title")
    tmdb_api.get("/movie/changes").respond(
        json={
            "page": 1,
            "total_pages": 1,
            "total_results": 1,
            "results": [{"id": 27205}],
        }
    )
    tmdb_api.get("/movie/27205").respond(json=tmdb_json("movie_details"))

    with django_capture_on_commit_callbacks(execute=True):
        tasks.sync_changes.apply().get()

    assert cache.get(f"movie:{movie.pk}:card") is None
    assert cached(lists_cached) == set()
