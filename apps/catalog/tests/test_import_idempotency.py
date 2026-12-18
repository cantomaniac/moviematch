"""Day 5 "done when": running the import twice creates no duplicates.

The whole flow runs for real (genres, providers, paging through discover,
batches, availability) against a fake TMDB, twice. Afterwards every catalog
table must hold exactly what it held after the first run.
"""

from io import StringIO

import httpx
import pytest
from django.core.management import call_command

from apps.catalog import tasks
from apps.catalog.models import Genre, Movie, MovieAvailability, Provider, SyncRun

pytestmark = pytest.mark.django_db

# 3 pages of popular movies. Movie 103 climbs from page 1 to page 2 while we
# page through, so TMDB lists it twice (it happens with real data too).
PAGES = [[101, 102, 103, 104], [103, 105, 106, 107], [108, 109]]
ALL_IDS = sorted({tmdb_id for page in PAGES for tmdb_id in page})


def movie_json(tmdb_id, base):
    """Inception's details with a new ID; each movie streams somewhere else."""
    pl = base["watch/providers"]["results"]["PL"]
    return base | {
        "id": tmdb_id,
        "title": f"Movie {tmdb_id}",
        "genres": base["genres"][: 1 + tmdb_id % 2],
        "watch/providers": {
            "results": {
                "PL": {"flatrate": pl["flatrate"]}
                if tmdb_id % 2
                else {"rent": pl["rent"]},
                "DE": base["watch/providers"]["results"]["DE"],
            }
        },
    }


@pytest.fixture
def fake_tmdb(tmdb_api, tmdb_json):
    base = tmdb_json("movie_details")
    tmdb_api.get("/genre/movie/list").respond(json=tmdb_json("genres"))
    tmdb_api.get("/watch/providers/movie").respond(json=tmdb_json("providers_pl"))

    def discover(request):
        number = int(request.url.params["page"])
        return httpx.Response(
            200,
            json={
                "page": number,
                "total_pages": len(PAGES),
                "total_results": sum(map(len, PAGES)),
                "results": [
                    {"id": i, "title": f"Movie {i}", "popularity": 1.0}
                    for i in PAGES[number - 1]
                ],
            },
        )

    tmdb_api.get("/discover/movie").mock(side_effect=discover)
    for tmdb_id in ALL_IDS:
        tmdb_api.get(f"/movie/{tmdb_id}").respond(json=movie_json(tmdb_id, base))
    return tmdb_api


@pytest.fixture
def small_batches(monkeypatch):
    # 9 movies in batches of 4: three batches, the last one partial.
    monkeypatch.setattr(tasks, "BATCH_SIZE", 4)


@pytest.fixture
def run_batches_now(monkeypatch):
    """Run queued batches immediately, as a worker would."""

    def delay(tmdb_ids, run_id=None):
        return tasks.refresh_movie_batch.apply(
            args=[tmdb_ids], kwargs={"run_id": run_id}
        )

    monkeypatch.setattr(tasks.refresh_movie_batch, "delay", delay)


def catalog_snapshot():
    """Everything the import writes, by natural keys (not PKs or timestamps:
    availability rows are deleted and re-inserted, so their PKs change)."""
    return {
        "movies": sorted(
            Movie.objects.values_list("tmdb_id", "title", "vote_average", "runtime")
        ),
        "movie_genres": sorted(
            Movie.genres.through.objects.values_list("movie__tmdb_id", "genre__tmdb_id")
        ),
        "genres": sorted(Genre.objects.values_list("tmdb_id", "name")),
        "providers": sorted(
            Provider.objects.values_list("tmdb_id", "name", "display_priority")
        ),
        "availability": sorted(
            MovieAvailability.objects.values_list(
                "movie__tmdb_id", "provider__tmdb_id", "country", "kind"
            )
        ),
    }


def initial_runs():
    return list(
        SyncRun.objects.filter(kind=SyncRun.Kind.INITIAL)
        .order_by("started_at")
        .values_list("status", "stats")
    )


@pytest.mark.usefixtures("fake_tmdb", "small_batches", "run_batches_now")
def test_importing_twice_creates_no_duplicates(settings):
    settings.TMDB_API_TOKEN = "test-token"
    settings.SUPPORTED_COUNTRIES = ["PL", "DE"]

    tasks.import_initial.apply(args=[3]).get()
    first = catalog_snapshot()
    tasks.import_initial.apply(args=[3]).get()
    second = catalog_snapshot()

    assert second == first
    # And the first run imported what we expect, so "equal" isn't "both empty".
    assert [m[0] for m in first["movies"]] == ALL_IDS  # 103 only once
    assert len(first["availability"]) == len(ALL_IDS) * 2  # one PL + one DE each
    assert len(first["genres"]) == 3
    # Netflix and Prime from the provider list, Apple TV and Pluto TV from movies.
    assert [p[1] for p in first["providers"]] == [
        "Apple TV",
        "Netflix",
        "Amazon Prime Video",
        "Pluto TV",
    ]


@pytest.mark.usefixtures("fake_tmdb", "small_batches", "run_batches_now")
def test_second_import_only_updates(settings):
    settings.TMDB_API_TOKEN = "test-token"
    settings.SUPPORTED_COUNTRIES = ["PL", "DE"]

    tasks.import_initial.apply(args=[3]).get()
    tasks.import_initial.apply(args=[3]).get()

    counts = {"batches": 3, "batches_done": 3, "pages": 3, "failed": 0}
    assert initial_runs() == [
        ("success", counts | {"created": 9, "updated": 0}),
        ("success", counts | {"created": 0, "updated": 9}),
    ]


@pytest.mark.usefixtures("fake_tmdb")
def test_queued_and_inline_imports_give_the_same_catalog(settings, monkeypatch):
    """The two ways to run the import must agree with each other."""
    settings.TMDB_API_TOKEN = "test-token"
    settings.SUPPORTED_COUNTRIES = ["PL", "DE"]
    monkeypatch.setattr(tasks, "BATCH_SIZE", 4)
    queued: list[list[int]] = []

    call_command("import_movies", "--pages", "3", "--inline", stdout=StringIO())
    inline = catalog_snapshot()

    # Then the queued path, with batches run right away.
    def delay(tmdb_ids, run_id=None):
        queued.append(tmdb_ids)
        return tasks.refresh_movie_batch.apply(
            args=[tmdb_ids], kwargs={"run_id": run_id}
        )

    monkeypatch.setattr(tasks.refresh_movie_batch, "delay", delay)
    tasks.import_initial.apply(args=[3]).get()

    assert catalog_snapshot() == inline
    assert queued == [[101, 102, 103, 104], [105, 106, 107, 108], [109]]
