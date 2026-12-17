"""Celery tasks that pull data from TMDB. They all run on the "sync" queue.

If TMDB is down, a task retries itself later (exponential backoff, up to 3
times); the client has already retried each request 5 times by then. A wrong
token (TMDBAuthError) is not retried: it needs a person to fix the config.
"""

from typing import Any

from celery import shared_task

from apps.catalog import services
from apps.catalog.tmdb import TMDBClient, TMDBUnavailable

# How many movies one refresh_movie_batch task handles.
BATCH_SIZE = 20

_retry_when_tmdb_is_down: dict[str, Any] = {
    "autoretry_for": (TMDBUnavailable,),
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


# One batch makes up to BATCH_SIZE requests, so 1 batch/s per worker keeps us
# at about 20 requests/s, well under TMDB's limit (~50/s).
@shared_task(
    name="catalog.refresh_movie_batch", rate_limit="1/s", **_retry_when_tmdb_is_down
)
def refresh_movie_batch(tmdb_ids: list[int]) -> dict[str, int]:
    with TMDBClient() as tmdb:
        return services.refresh_movies(tmdb_ids, tmdb).as_dict()
