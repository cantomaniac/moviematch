"""Nightly sync: refresh catalog movies that TMDB changed since the last sync."""

import datetime
import itertools

import httpx
import pytest
from django.utils import timezone

from apps.catalog import services, tasks
from apps.catalog.models import Movie, SyncRun
from apps.catalog.tests.factories import make_movie
from config.celery import app as celery_app

pytestmark = pytest.mark.django_db

Kind, Status = SyncRun.Kind, SyncRun.Status
D = datetime.date


@pytest.fixture
def today(monkeypatch):
    """Pin "today" to 18 Dec 2026."""
    day = D(2026, 12, 18)
    monkeypatch.setattr(timezone, "localdate", lambda *args: day)
    return day


def finished_run(kind, status, started):
    start = timezone.make_aware(datetime.datetime.combine(started, datetime.time(3)))
    return SyncRun.objects.create(
        kind=kind,
        status=status,
        started_at=start,
        finished_at=None if status == Status.RUNNING else start,
    )


def changes_page(ids, page=1, total_pages=1):
    return {
        "page": page,
        "total_pages": total_pages,
        "total_results": len(ids),
        "results": [{"id": i, "adult": False} for i in ids],
    }


# Windows


@pytest.mark.parametrize(
    ("start", "end", "windows"),
    [
        (D(2026, 12, 1), D(2026, 12, 1), [(D(2026, 12, 1), D(2026, 12, 1))]),
        (D(2026, 12, 1), D(2026, 12, 14), [(D(2026, 12, 1), D(2026, 12, 14))]),
        (
            D(2026, 12, 1),
            D(2026, 12, 30),
            [
                (D(2026, 12, 1), D(2026, 12, 14)),
                (D(2026, 12, 15), D(2026, 12, 28)),
                (D(2026, 12, 29), D(2026, 12, 30)),
            ],
        ),
        (D(2026, 12, 2), D(2026, 12, 1), []),
    ],
    ids=["one-day", "exactly-14", "split", "empty"],
)
def test_date_windows(start, end, windows):
    assert list(services.date_windows(start, end)) == windows


def test_windows_never_exceed_14_days_and_leave_no_gaps():
    start, end = D(2026, 1, 1), D(2026, 12, 31)
    windows = list(services.date_windows(start, end))

    assert windows[0][0] == start
    assert windows[-1][1] == end
    for (_, prev_end), (next_start, _) in itertools.pairwise(windows):
        assert next_start == prev_end + datetime.timedelta(days=1)
    assert all((e - s).days + 1 <= 14 for s, e in windows)


# Where the window starts


def test_without_any_successful_sync_look_back_one_day(today):
    finished_run(Kind.CHANGES, Status.FAILED, D(2026, 12, 1))

    assert services.changes_since() == D(2026, 12, 17)


def test_window_starts_at_the_last_successful_changes_sync(today):
    finished_run(Kind.CHANGES, Status.SUCCESS, D(2026, 12, 10))
    finished_run(Kind.CHANGES, Status.SUCCESS, D(2026, 12, 15))

    assert services.changes_since() == D(2026, 12, 15)


def test_an_import_counts_as_a_starting_point(today):
    finished_run(Kind.CHANGES, Status.SUCCESS, D(2026, 12, 10))
    finished_run(Kind.INITIAL, Status.SUCCESS, D(2026, 12, 16))

    assert services.changes_since() == D(2026, 12, 16)


@pytest.mark.parametrize("status", [Status.FAILED, Status.RUNNING])
def test_unfinished_or_failed_runs_dont_move_the_window(today, status):
    finished_run(Kind.CHANGES, Status.SUCCESS, D(2026, 12, 10))
    finished_run(Kind.CHANGES, status, D(2026, 12, 17))

    assert services.changes_since() == D(2026, 12, 10)


def test_other_kinds_dont_move_the_window(today):
    finished_run(Kind.CHANGES, Status.SUCCESS, D(2026, 12, 10))
    finished_run(Kind.GENRES, Status.SUCCESS, D(2026, 12, 17))
    finished_run(Kind.PROVIDERS, Status.SUCCESS, D(2026, 12, 17))

    assert services.changes_since() == D(2026, 12, 10)


# Fetching changed IDs


def test_changed_ids_cover_every_page_and_window(tmdb, tmdb_api):
    responses = {
        ("2026-12-01", "1"): changes_page([1, 2], page=1, total_pages=2),
        ("2026-12-01", "2"): changes_page([3], page=2, total_pages=2),
        ("2026-12-15", "1"): changes_page([3, 4]),  # 3 changed again
    }
    route = tmdb_api.get("/movie/changes").mock(
        side_effect=lambda request: httpx.Response(
            200,
            json=responses[
                (request.url.params["start_date"], request.url.params["page"])
            ],
        )
    )

    ids = services.changed_movie_ids(tmdb, D(2026, 12, 1), D(2026, 12, 20))

    assert ids == {1, 2, 3, 4}
    assert route.call_count == 3


def test_only_movies_in_the_catalog_are_kept(monkeypatch):
    monkeypatch.setattr(services, "_LOOKUP_CHUNK", 2)  # several lookups
    for tmdb_id in (5, 1, 9):
        make_movie(tmdb_id=tmdb_id)

    assert services.in_catalog([9, 8, 7, 5, 3, 1]) == [1, 5, 9]
    assert services.in_catalog([]) == []


# The task


@pytest.fixture
def catalog():
    """Two movies already imported, with stale titles."""
    make_movie("Old title", tmdb_id=27205)
    make_movie("Untouched", tmdb_id=122906)


@pytest.mark.usefixtures("tmdb_settings", "run_batches_now", "catalog")
def test_sync_changes_refreshes_changed_catalog_movies(today, tmdb_api, tmdb_json):
    finished_run(Kind.INITIAL, Status.SUCCESS, D(2026, 12, 16))
    changes = tmdb_api.get("/movie/changes").respond(
        json=changes_page([27205, 555, 777])  # 555 and 777 aren't ours
    )
    tmdb_api.get("/movie/27205").respond(json=tmdb_json("movie_details"))

    result = tasks.sync_changes.apply().get()

    params = changes.calls.last.request.url.params
    assert (params["start_date"], params["end_date"]) == ("2026-12-16", "2026-12-18")
    assert Movie.objects.get(tmdb_id=27205).title == "Inception"
    assert Movie.objects.get(tmdb_id=122906).title == "Untouched"
    run = SyncRun.objects.get(kind=Kind.CHANGES)
    assert result["run_id"] == run.pk
    assert run.status == Status.SUCCESS
    assert run.stats == {
        "start_date": "2026-12-16",
        "end_date": "2026-12-18",
        "changed": 3,
        "in_catalog": 1,
        "batches": 1,
        "batches_done": 1,
        "created": 0,
        "updated": 1,
        "failed": 0,
    }


@pytest.mark.usefixtures("tmdb_settings", "catalog")
def test_quiet_night_succeeds_without_batches(today, tmdb_api):
    tmdb_api.get("/movie/changes").respond(json=changes_page([555]))

    tasks.sync_changes.apply().get()

    run = SyncRun.objects.get(kind=Kind.CHANGES)
    assert run.status == Status.SUCCESS
    assert (run.stats["in_catalog"], run.stats["batches"]) == (0, 0)


@pytest.mark.usefixtures("tmdb_settings", "catalog")
def test_failed_night_is_covered_by_the_next_one(today, tmdb_api, monkeypatch):
    finished_run(Kind.CHANGES, Status.SUCCESS, D(2026, 12, 15))
    tmdb_api.get("/movie/changes").respond(401)

    assert tasks.sync_changes.apply().failed()

    failed = SyncRun.objects.get(kind=Kind.CHANGES, status=Status.FAILED)
    assert failed.error.startswith("TMDBAuthError")
    # Two days later TMDB works again: the window still starts on the 15th.
    monkeypatch.setattr(timezone, "localdate", lambda *args: D(2026, 12, 20))
    route = tmdb_api.get("/movie/changes").respond(json=changes_page([]))

    tasks.sync_changes.apply().get()

    assert route.calls.last.request.url.params["start_date"] == "2026-12-15"


# Schedule


@pytest.mark.parametrize(
    ("entry", "task", "when"),
    [
        ("catalog-sync-changes", "catalog.sync_changes", "daily at 03:00"),
        ("catalog-sync-genres", "catalog.sync_genres", "Sunday at 02:00"),
        ("catalog-sync-providers", "catalog.sync_providers", "Sunday at 02:15"),
        ("catalog-import-popular", "catalog.import_popular", "Monday at 04:00"),
    ],
)
def test_beat_schedule(entry, task, when):
    scheduled = celery_app.conf.beat_schedule[entry]
    crontab = scheduled["schedule"]

    assert scheduled["task"] == task
    assert task in celery_app.tasks  # the name matches a real task
    day, time = when.split(" at ")
    hour, minute = map(int, time.split(":"))
    assert (crontab.hour, crontab.minute) == ({hour}, {minute})
    # Celery numbers weekdays from Sunday = 0.
    days = {"daily": set(range(7)), "Sunday": {0}, "Monday": {1}}
    assert crontab.day_of_week == days[day]


def test_every_catalog_task_is_scheduled_or_queued_by_another():
    """A new periodic task that never got a Beat entry would silently never run."""
    scheduled = {entry["task"] for entry in celery_app.conf.beat_schedule.values()}
    queued_by_others = {"catalog.refresh_movie_batch", "catalog.import_initial"}
    catalog_tasks = {name for name in celery_app.tasks if name.startswith("catalog.")}

    assert catalog_tasks == scheduled | queued_by_others
