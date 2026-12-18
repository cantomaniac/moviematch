"""Every sync leaves a SyncRun behind: running, then success or failed."""

from io import StringIO

import httpx
import pytest
from django.core.management import call_command

from apps.catalog import services, tasks
from apps.catalog.models import SyncRun
from apps.catalog.services import SyncStats
from apps.catalog.tmdb import TMDBAuthError

pytestmark = pytest.mark.django_db

Kind, Status = SyncRun.Kind, SyncRun.Status


# track_sync: work that finishes in one go


def test_track_sync_records_success_with_stats():
    with services.track_sync(Kind.GENRES) as run:
        assert SyncRun.objects.get().status == Status.RUNNING
        run.stats = {"created": 3, "updated": 0, "failed": 0}

    run.refresh_from_db()
    assert run.status == Status.SUCCESS
    assert run.stats == {"created": 3, "updated": 0, "failed": 0}
    assert run.finished_at is not None
    assert run.error == ""


def test_track_sync_records_failure_and_reraises():
    with pytest.raises(TMDBAuthError), services.track_sync(Kind.PROVIDERS):
        raise TMDBAuthError("TMDB rejected the API token.")

    run = SyncRun.objects.get()
    assert run.status == Status.FAILED
    assert run.error == "TMDBAuthError: TMDB rejected the API token."
    assert run.finished_at is not None


def test_genre_sync_is_recorded(tmdb, tmdb_api, tmdb_json):
    tmdb_api.get("/genre/movie/list").respond(json=tmdb_json("genres"))

    services.sync_genres(tmdb)

    run = SyncRun.objects.get()
    assert (run.kind, run.status) == (Kind.GENRES, Status.SUCCESS)
    assert run.stats == {"created": 3, "updated": 0, "failed": 0}


def test_failed_genre_sync_is_recorded(tmdb, tmdb_api):
    tmdb_api.get("/genre/movie/list").respond(401)

    with pytest.raises(TMDBAuthError):
        services.sync_genres(tmdb)

    run = SyncRun.objects.get()
    assert (run.kind, run.status) == (Kind.GENRES, Status.FAILED)
    assert run.error.startswith("TMDBAuthError")


def test_provider_sync_is_recorded(tmdb, tmdb_api, tmdb_json):
    tmdb_api.get("/watch/providers/movie").respond(json=tmdb_json("providers_pl"))

    services.sync_providers(tmdb, ["PL", "DE"])

    run = SyncRun.objects.get()
    assert (run.kind, run.status) == (Kind.PROVIDERS, Status.SUCCESS)
    assert run.stats == {"created": 2, "updated": 0, "failed": 0, "countries": 2}


# Fanned-out runs: batches report back


def open_run():
    return services.start_run(Kind.INITIAL, pages=1)


def test_run_closes_when_the_last_batch_reports():
    run = open_run()
    services.set_batch_total(run.pk, 2)

    services.record_batch(run.pk, SyncStats(created=20))
    run.refresh_from_db()
    assert run.status == Status.RUNNING

    services.record_batch(run.pk, SyncStats(created=5, updated=10, failed=1))
    run.refresh_from_db()
    assert run.status == Status.SUCCESS
    assert run.stats == {
        "pages": 1,
        "created": 25,
        "updated": 10,
        "failed": 1,
        "batches": 2,
        "batches_done": 2,
    }


def test_run_closes_when_batches_finish_before_the_total_is_known():
    run = open_run()
    services.record_batch(run.pk, SyncStats(created=20))
    services.record_batch(run.pk, SyncStats(created=20))
    run.refresh_from_db()
    assert run.status == Status.RUNNING  # still queueing, maybe more to come

    services.set_batch_total(run.pk, 2)

    run.refresh_from_db()
    assert run.status == Status.SUCCESS


def test_run_with_no_batches_closes_at_once():
    run = open_run()

    services.set_batch_total(run.pk, 0)

    run.refresh_from_db()
    assert run.status == Status.SUCCESS


def test_a_batch_that_gave_up_fails_the_run():
    run = open_run()
    services.set_batch_total(run.pk, 3)

    services.record_batch(run.pk, SyncStats(created=20))
    services.record_batch(run.pk, SyncStats(failed=20), error="first problem")
    services.record_batch(run.pk, SyncStats(failed=20), error="second problem")

    run.refresh_from_db()
    assert run.status == Status.FAILED
    assert run.error == "first problem"
    assert (run.stats["created"], run.stats["failed"]) == (20, 40)


def test_failed_run_keeps_counting_late_batches_but_stays_failed():
    run = open_run()
    services.fail_run(run.pk, RuntimeError("TMDB went away"))

    services.record_batch(run.pk, SyncStats(created=20))
    services.set_batch_total(run.pk, 1)

    run.refresh_from_db()
    assert run.status == Status.FAILED
    assert run.error == "RuntimeError: TMDB went away"
    assert run.stats["created"] == 20


# Tasks


@pytest.fixture
def inception(tmdb_json):
    return tmdb_json("movie_details")


@pytest.mark.usefixtures("tmdb_settings")
def test_batch_task_reports_to_its_run(tmdb_api, inception):
    run = open_run()
    tmdb_api.get("/movie/27205").respond(json=inception)

    tasks.refresh_movie_batch.apply(args=[[27205]], kwargs={"run_id": run.pk}).get()

    run.refresh_from_db()
    assert (run.stats["created"], run.stats["batches_done"]) == (1, 1)


@pytest.mark.usefixtures("tmdb_settings")
def test_batch_task_without_a_run_records_nothing(tmdb_api, inception):
    tmdb_api.get("/movie/27205").respond(json=inception)

    tasks.refresh_movie_batch.apply(args=[[27205]]).get()

    assert not SyncRun.objects.exists()


@pytest.mark.usefixtures("tmdb_settings")
def test_batch_task_that_gives_up_is_counted_as_failed(tmdb_api):
    run = open_run()
    services.set_batch_total(run.pk, 1)
    tmdb_api.get("/movie/1").respond(401)  # not retried

    result = tasks.refresh_movie_batch.apply(args=[[1, 2]], kwargs={"run_id": run.pk})

    assert result.failed()
    run.refresh_from_db()
    assert run.status == Status.FAILED
    assert run.stats["failed"] == 2
    assert run.error.startswith("A batch of 2 movies failed: TMDBAuthError")


@pytest.fixture
def run_batches_now(monkeypatch):
    """Run queued batches immediately, as a worker would (only faster)."""

    def delay(tmdb_ids, run_id=None):
        return tasks.refresh_movie_batch.apply(
            args=[tmdb_ids], kwargs={"run_id": run_id}
        )

    monkeypatch.setattr(tasks.refresh_movie_batch, "delay", delay)


@pytest.fixture
def fake_tmdb(tmdb_api, tmdb_json, inception):
    tmdb_api.get("/genre/movie/list").respond(json=tmdb_json("genres"))
    tmdb_api.get("/watch/providers/movie").respond(json=tmdb_json("providers_pl"))
    tmdb_api.get("/movie/27205").respond(json=inception)
    tmdb_api.get("/movie/122906").respond(json=inception | {"id": 122906})
    return tmdb_api


@pytest.mark.usefixtures("tmdb_settings", "run_batches_now")
def test_import_records_one_run_per_step(fake_tmdb, tmdb_json):
    fake_tmdb.get("/discover/movie").respond(
        json=tmdb_json("discover") | {"total_pages": 1}
    )

    result = tasks.import_initial.apply(args=[1]).get()

    runs = {run.kind: run for run in SyncRun.objects.all()}
    assert set(runs) == {Kind.GENRES, Kind.PROVIDERS, Kind.INITIAL}
    assert all(run.status == Status.SUCCESS for run in runs.values())
    initial = runs[Kind.INITIAL]
    assert result["run_id"] == initial.pk
    assert initial.stats == {
        "pages": 1,
        "created": 2,
        "updated": 0,
        "failed": 0,
        "batches": 1,
        "batches_done": 1,
    }


@pytest.mark.usefixtures("tmdb_settings", "run_batches_now")
def test_import_that_breaks_while_paging_fails_its_run(
    fake_tmdb, tmdb_json, monkeypatch
):
    # Page 1's two movies fill a batch, so it is queued before page 2 fails.
    monkeypatch.setattr(tasks, "BATCH_SIZE", 2)
    pages = {
        "1": httpx.Response(200, json=tmdb_json("discover") | {"total_pages": 2}),
        "2": httpx.Response(401),
    }
    fake_tmdb.get("/discover/movie").mock(
        side_effect=lambda request: pages[request.url.params["page"]]
    )

    result = tasks.import_initial.apply(args=[2])

    assert result.failed()
    initial = SyncRun.objects.get(kind=Kind.INITIAL)
    assert initial.status == Status.FAILED
    assert initial.error.startswith("TMDBAuthError")
    # The batch queued before the failure still ran and reported.
    assert (initial.stats["created"], initial.stats["batches_done"]) == (2, 1)


@pytest.mark.usefixtures("tmdb_settings")
def test_inline_import_records_its_run(fake_tmdb, tmdb_json):
    fake_tmdb.get("/discover/movie").respond(
        json=tmdb_json("discover") | {"total_pages": 1}
    )

    call_command("import_movies", "--pages", "1", "--inline", stdout=StringIO())

    initial = SyncRun.objects.get(kind=Kind.INITIAL)
    assert initial.status == Status.SUCCESS
    assert initial.stats == {"created": 2, "updated": 0, "failed": 0, "pages": 1}
