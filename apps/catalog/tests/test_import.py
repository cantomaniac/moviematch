"""Initial import: paging through popular movies, the task and the command."""

from io import StringIO
from types import SimpleNamespace

import httpx
import pytest
from django.core.management import CommandError, call_command

from apps.catalog import services, tasks
from apps.catalog.models import Genre, Movie, Provider

pytestmark = pytest.mark.django_db


def discover_page(page, ids, total_pages):
    return {
        "page": page,
        "total_pages": total_pages,
        "total_results": total_pages * 20,
        "results": [{"id": i, "title": f"Movie {i}", "popularity": 1.0} for i in ids],
    }


@pytest.fixture
def popular(tmdb_api):
    """Fake discover: `popular(pages)` serves the given lists of IDs."""

    def serve(pages):
        def respond(request):
            number = int(request.url.params["page"])
            return httpx.Response(
                200, json=discover_page(number, pages[number - 1], len(pages))
            )

        return tmdb_api.get("/discover/movie").mock(side_effect=respond)

    return serve


# discover_popular_ids


def test_ids_come_in_batches_across_pages(tmdb, popular):
    popular([[1, 2, 3], [4, 5, 6], [7]])

    batches = list(services.discover_popular_ids(tmdb, pages=3, batch_size=2))

    assert batches == [[1, 2], [3, 4], [5, 6], [7]]


def test_ids_that_move_between_pages_are_yielded_once(tmdb, popular):
    # Movie 3 climbed while we paged: it is on page 1 and again on page 2.
    popular([[1, 2, 3], [3, 4]])

    batches = list(services.discover_popular_ids(tmdb, pages=2, batch_size=20))

    assert batches == [[1, 2, 3, 4]]


def test_only_the_requested_pages_are_fetched(tmdb, popular):
    route = popular([[1], [2], [3]])

    list(services.discover_popular_ids(tmdb, pages=2, batch_size=20))

    assert route.call_count == 2


def test_stops_when_tmdb_has_no_more_pages(tmdb, popular):
    route = popular([[1], [2]])

    batches = list(services.discover_popular_ids(tmdb, pages=10, batch_size=20))

    assert batches == [[1, 2]]
    assert route.call_count == 2


@pytest.mark.parametrize("pages", [0, -1, 501])
def test_page_count_is_validated(tmdb, pages):
    with pytest.raises(ValueError, match="between 1 and 500"):
        list(services.discover_popular_ids(tmdb, pages=pages, batch_size=20))


# import_initial task


@pytest.fixture
def queued(monkeypatch):
    """Record refresh_movie_batch.delay calls instead of sending them to Redis."""
    calls = []
    monkeypatch.setattr(
        tasks.refresh_movie_batch, "delay", lambda ids, run_id: calls.append(ids)
    )
    return calls


@pytest.fixture
def genres_and_providers(tmdb_api, tmdb_json):
    tmdb_api.get("/genre/movie/list").respond(json=tmdb_json("genres"))
    tmdb_api.get("/watch/providers/movie").respond(json=tmdb_json("providers_pl"))


@pytest.mark.usefixtures("tmdb_settings", "genres_and_providers")
def test_import_initial_syncs_lists_then_queues_batches(popular, queued):
    ids = list(range(1, 46))  # 45 movies over 3 pages
    popular([ids[:20], ids[20:40], ids[40:]])

    result = tasks.import_initial.apply(args=[3]).get()

    assert result == {
        "run_id": result["run_id"],
        "pages": 3,
        "batches": 3,
        "movies": 45,
    }
    assert queued == [ids[:20], ids[20:40], ids[40:]]
    assert Genre.objects.count() == 3
    assert Provider.objects.count() == 2


def test_import_initial_runs_on_the_sync_queue():
    from config.celery import app

    assert app.amqp.router.route({}, "catalog.import_initial")["queue"].name == "sync"


# import_movies command


def run_command(*args):
    out = StringIO()
    call_command("import_movies", *args, stdout=out)
    return out.getvalue()


@pytest.mark.parametrize("pages", ["0", "501"])
def test_command_rejects_bad_page_counts(pages):
    with pytest.raises(CommandError, match="between 1 and 500"):
        run_command("--pages", pages)


@pytest.fixture
def sent(monkeypatch):
    """Page counts passed to import_initial.delay (nothing reaches Redis)."""
    calls = []

    def fake_delay(pages):
        calls.append(pages)
        return SimpleNamespace(id="task-123")

    monkeypatch.setattr(tasks.import_initial, "delay", fake_delay)
    return calls


def test_command_queues_the_import_by_default(sent):
    output = run_command("--pages", "7")

    assert sent == [7]
    assert "task-123" in output


def test_command_default_is_250_pages(sent):
    run_command()

    assert sent == [250]


@pytest.mark.usefixtures("tmdb_settings", "genres_and_providers")
def test_command_inline_imports_without_a_worker(tmdb_api, tmdb_json, popular):
    popular([[27205, 122906]])
    movie = tmdb_json("movie_details")
    tmdb_api.get("/movie/27205").respond(json=movie)
    tmdb_api.get("/movie/122906").respond(json=movie | {"id": 122906})

    output = run_command("--pages", "1", "--inline")

    assert sorted(Movie.objects.values_list("tmdb_id", flat=True)) == [27205, 122906]
    assert "{'created': 2, 'updated': 0, 'failed': 0}" in output


@pytest.mark.usefixtures("tmdb_settings")
def test_command_inline_reports_tmdb_failures(tmdb_api):
    tmdb_api.get("/genre/movie/list").respond(401)

    with pytest.raises(CommandError, match="TMDB failed"):
        run_command("--pages", "1", "--inline")
