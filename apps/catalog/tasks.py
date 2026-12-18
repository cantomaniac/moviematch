"""Celery tasks that pull data from TMDB. They all run on the "sync" queue.

If TMDB is down, a task retries itself later (exponential backoff, up to 3
times); the client has already retried each request 5 times by then. The same
goes for temporary database errors such as a deadlock between parallel
batches: everything is an upsert, so running a batch again is safe. A wrong
token (TMDBAuthError) is not retried: it needs a person to fix the config.
"""

from typing import Any

from celery import Task, shared_task
from django.db import OperationalError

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
        run = services.start_run(SyncRun.Kind.INITIAL, pages=pages)
        batches = movies = 0
        try:
            for batch in services.discover_popular_ids(tmdb, pages, BATCH_SIZE):
                refresh_movie_batch.delay(batch, run_id=run.pk)
                batches += 1
                movies += len(batch)
        except Exception as error:
            # Batches already queued still report; the run stays failed.
            services.fail_run(run.pk, error)
            raise
    services.set_batch_total(run.pk, batches)
    return {"run_id": run.pk, "pages": pages, "batches": batches, "movies": movies}
