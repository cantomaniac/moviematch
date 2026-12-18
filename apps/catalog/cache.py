"""Cache keys for catalog data, and the functions that clear them.

Every key name lives here, so the code that fills the cache (the catalog API)
and the syncs that clear it can't disagree on spelling. See spec §8.4.

Clearing always waits for the database transaction to commit: deleting first
would let a request that arrives before the commit cache the *old* rows for
another 24 hours.
"""

from collections.abc import Callable, Iterable
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import transaction

TTL = 24 * 60 * 60  # seconds; syncs clear keys sooner when data changes

GENRES_KEY = "genres:all"
MEAN_RATING_KEY = "catalog:mean_rating"


def providers_key(country: str) -> str:
    return f"providers:{country}"


def movie_card_key(movie_id: int) -> str:
    return f"movie:{movie_id}:card"


def remember(key: str, build: Callable[[], Any]) -> Any:
    """The cached value for `key`; on a miss, build it and keep it for TTL.

    Store plain data (lists and dicts), not querysets or serializers: it's
    pickled into Redis and must still load after a deploy changes the code.
    """
    return cache.get_or_set(key, build, TTL)


def list_keys() -> list[str]:
    """Every key built from the whole catalog rather than one movie."""
    return [
        GENRES_KEY,
        MEAN_RATING_KEY,
        *(providers_key(country) for country in settings.SUPPORTED_COUNTRIES),
    ]


def forget_movies(movie_ids: Iterable[int]) -> None:
    """Clear the cards of these movies (our IDs, not TMDB's) after commit."""
    keys = [movie_card_key(movie_id) for movie_id in movie_ids]
    if keys:
        transaction.on_commit(lambda: cache.delete_many(keys))


def forget_lists() -> None:
    """Clear genre and provider lists and the mean rating after commit.

    Called when any sync run finishes: a genre or provider sync changes the
    lists, and movie batches can add genres and providers and change the
    mean rating. It's a handful of keys, so clearing all of them is simpler
    than working out which changed.
    """
    keys = list_keys()
    transaction.on_commit(lambda: cache.delete_many(keys))
