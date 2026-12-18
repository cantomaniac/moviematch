"""Weekly popular import: how new movies get into the catalog."""

import datetime

import httpx
import pytest
from django.utils import timezone

from apps.catalog import services, tasks
from apps.catalog.models import Movie, SyncRun
from apps.catalog.tests.factories import make_movie

pytestmark = pytest.mark.django_db

Kind, Status = SyncRun.Kind, SyncRun.Status


@pytest.fixture
def popular_now(tmdb_api, tmdb_json):
    """TMDB's popular list: 2 pages; 27205 is new to us, 122906 we already have."""
    pages = {1: [27205], 2: [122906]}

    def discover(request):
        number = int(request.url.params["page"])
        return httpx.Response(
            200,
            json={
                "page": number,
                "total_pages": len(pages),
                "total_results": 2,
                "results": [
                    {"id": i, "title": f"Movie {i}", "popularity": 9.0}
                    for i in pages[number]
                ],
            },
        )

    movie = tmdb_json("movie_details")
    tmdb_api.get("/movie/27205").respond(json=movie)
    tmdb_api.get("/movie/122906").respond(json=movie | {"id": 122906})
    return tmdb_api.get("/discover/movie").mock(side_effect=discover)


@pytest.mark.usefixtures("tmdb_settings", "run_batches_now")
def test_weekly_import_adds_new_popular_movies(popular_now, monkeypatch):
    monkeypatch.setattr(tasks, "BATCH_SIZE", 1)
    make_movie("Already here", tmdb_id=122906)

    result = tasks.import_popular.apply().get()

    assert sorted(Movie.objects.values_list("tmdb_id", flat=True)) == [27205, 122906]
    run = SyncRun.objects.get()
    assert result["run_id"] == run.pk
    assert (run.kind, run.status) == (Kind.POPULAR, Status.SUCCESS)
    assert run.stats == {
        "pages": 25,
        "batches": 2,
        "batches_done": 2,
        "created": 1,
        "updated": 1,
        "failed": 0,
    }


@pytest.mark.usefixtures("tmdb_settings", "run_batches_now")
def test_weekly_import_asks_for_the_top_500_by_default(popular_now):
    tasks.import_popular.apply().get()

    # 25 pages were allowed; TMDB only had 2 here, so it stopped there.
    assert tasks.POPULAR_PAGES == 25
    assert [c.request.url.params["page"] for c in popular_now.calls] == ["1", "2"]


@pytest.mark.usefixtures("tmdb_settings", "run_batches_now")
def test_weekly_import_skips_the_genre_and_provider_lists(popular_now):
    # tmdb_api fails the test on any request without a route, and only
    # discover and movie details have one.
    tasks.import_popular.apply().get()

    assert set(SyncRun.objects.values_list("kind", flat=True)) == {Kind.POPULAR}


def test_popular_import_doesnt_move_the_nightly_window():
    """It refreshes only the top 500, not the whole catalog, so the nightly
    sync must still cover everything since the last full sync."""
    started = timezone.now() - datetime.timedelta(days=3)
    SyncRun.objects.create(
        kind=Kind.CHANGES,
        status=Status.SUCCESS,
        started_at=started,
        finished_at=started,
    )
    SyncRun.objects.create(
        kind=Kind.POPULAR,
        status=Status.SUCCESS,
        started_at=timezone.now(),
        finished_at=timezone.now(),
    )

    assert services.changes_since() == timezone.localtime(started).date()
