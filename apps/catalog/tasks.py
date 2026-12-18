"""Celery tasks that pull data from TMDB. They all run on the "sync" queue.

If TMDB is down, a task retries itself later (exponential backoff, up to 3
times); the client has already retried each request 5 times by then. The same
goes for temporary database errors such as a deadlock between parallel
batches: everything is an upsert, so running a batch again is safe. A wrong
token (TMDBAuthError) is not retried: it needs a person to fix the config.
"""

from collections.abc import Callable, Iterable, Iterator
from typing import Any

from celery import Task, shared_task
from django.db import OperationalError
from django.utils import timezone

from apps.catalog import services
from apps.catalog.models import SyncRun
from apps.catalog.tmdb import TMDBClient, TMDBUnavailable

# How many movies one refresh_movie_batch task handles.
BATCH_SIZE = 20

_retry_when_tmdb_is_down: dict[str, Any] = {
    "autoretry_for": (TMDBUnavailable, OperationalError),
    "retry_backoff": 60,  # 60s, 120s, 240s (with jitter)
    "retry_backoff_max": 600,
    "max_retries": 3,
}


@shared_task(name="catalog.sync_genres", **_retry_when_tmdb_is_down)
def sync_genres() -> dict[str, int]:
    with TMDBClient() as tmdb:
        return services.sync_genres(tmdb).as_dict()


@shared_task(name="catalog.sync_providers", **_retry_when_tmdb_is_down)
def sync_providers() -> dict[str, int]:
    with TMDBClient() as tmdb:
        return services.sync_providers(tmdb).as_dict()


class _BatchTask(Task):
    def on_failure(
        self,
        exc: Exception,
        task_id: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        einfo: Any,
    ) -> None:
        """The batch gave up (after its retries): count it in its run."""
        run_id = kwargs.get("run_id")
        if run_id is not None:
            tmdb_ids = args[0] if args else kwargs["tmdb_ids"]
            services.record_batch(
                run_id,
                services.SyncStats(failed=len(tmdb_ids)),
                error=f"A batch of {len(tmdb_ids)} movies failed: "
                f"{type(exc).__name__}: {exc}",
            )


# One batch makes up to BATCH_SIZE requests, so 1 batch/s per worker keeps us
# at about 20 requests/s, well under TMDB's limit (~50/s).
@shared_task(
    base=_BatchTask,
    name="catalog.refresh_movie_batch",
    rate_limit="1/s",
    **_retry_when_tmdb_is_down,
)
def refresh_movie_batch(
    tmdb_ids: list[int], run_id: int | None = None
) -> dict[str, int]:
    """Refresh some movies; with run_id, add the counts to that SyncRun."""
    with TMDBClient() as tmdb:
        stats = services.refresh_movies(tmdb_ids, tmdb)
    if run_id is not None:
        services.record_batch(run_id, stats)
    return stats.as_dict()


@shared_task(name="catalog.import_initial", **_retry_when_tmdb_is_down)
def import_initial(pages: int) -> dict[str, int]:
    """Fill the catalog with TMDB's most popular movies (20 per page).

    Genres and providers come first (each with its own SyncRun), then one
    refresh_movie_batch task is queued per BATCH_SIZE movie IDs; the batches
    do the slow part in parallel and report to the "initial" SyncRun, which
    stays "running" until the last one is done.

    If this task is retried it starts over with a new run, which is safe:
    everything is an upsert, so already imported movies are just refreshed.
    """
    with TMDBClient() as tmdb:
        services.sync_genres(tmdb)
        services.sync_providers(tmdb)
        return _import_popular_pages(tmdb, SyncRun.Kind.INITIAL, pages)


# The weekly import looks at the top 500 movies (25 pages of 20).
POPULAR_PAGES = 25


@shared_task(name="catalog.import_popular", **_retry_when_tmdb_is_down)
def import_popular(pages: int = POPULAR_PAGES) -> dict[str, int]:
    """Weekly: add movies that became popular since the import.

    sync_changes only refreshes movies we already have, so without this the
    catalog would never grow. Movies only get recommended once they have
    enough votes, which is roughly when they enter the popular list, so
    the top 500 each week is enough. Movies already here are refreshed.

    Genres and providers aren't synced first (their own weekly tasks run on
    Sunday); a movie still adds any genre or provider we don't have yet.
    """
    with TMDBClient() as tmdb:
        return _import_popular_pages(tmdb, SyncRun.Kind.POPULAR, pages)


def _import_popular_pages(tmdb: TMDBClient, kind: str, pages: int) -> dict[str, int]:
    run = services.start_run(kind, pages=pages)
    batches, movies = _queue_batches(
        run, lambda: services.discover_popular_ids(tmdb, pages, BATCH_SIZE)
    )
    return {"run_id": run.pk, "pages": pages, "batches": batches, "movies": movies}


@shared_task(name="catalog.sync_changes", **_retry_when_tmdb_is_down)
def sync_changes() -> dict[str, Any]:
    """Refresh catalog movies TMDB changed since the last successful sync.

    Runs nightly (Beat, 03:00 UTC). Only movies already in our catalog are
    refreshed; TMDB reports ~10,000 changes a day, most for movies we never
    imported. The window starts where the last successful sync started, so
    a missed or failed night is covered by the next one.
    """
    start = services.changes_since()
    end = timezone.localdate()
    run = services.start_run(
        SyncRun.Kind.CHANGES, start_date=start.isoformat(), end_date=end.isoformat()
    )
    with TMDBClient() as tmdb:
        changed: set[int] = set()

        def batches() -> Iterator[list[int]]:
            changed.update(services.changed_movie_ids(tmdb, start, end))
            ids = services.in_catalog(changed)
            services.add_run_stats(run.pk, changed=len(changed), in_catalog=len(ids))
            for i in range(0, len(ids), BATCH_SIZE):
                yield ids[i : i + BATCH_SIZE]

        batch_count, movies = _queue_batches(run, batches)
    return {
        "run_id": run.pk,
        "window": f"{start}..{end}",
        "changed": len(changed),
        "in_catalog": movies,
        "batches": batch_count,
    }


def _queue_batches(
    run: SyncRun, batches: Callable[[], Iterable[list[int]]]
) -> tuple[int, int]:
    """Queue a refresh_movie_batch per batch, all reporting to `run`.

    Returns (batches, movies). If producing the batches fails, the run is
    marked failed; batches already queued still report but can't revive it.
    """
    count = movies = 0
    try:
        for batch in batches():
            refresh_movie_batch.delay(batch, run_id=run.pk)
            count += 1
            movies += len(batch)
    except Exception as error:
        services.fail_run(run.pk, error)
        raise
    services.set_batch_total(run.pk, count)
    return count, movies
