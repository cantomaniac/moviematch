"""Write operations on the catalog: copying TMDB data into our tables.

Every function here is idempotent: running it twice with the same TMDB data
leaves the database exactly as running it once (upserts keyed on `tmdb_id`).
The TMDB client is passed in, so callers decide its lifetime and tests can
fake TMDB.
"""

import datetime
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

import structlog
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.catalog import cache as catalog_cache
from apps.catalog.models import Genre, Movie, MovieAvailability, Provider, SyncRun
from apps.catalog.tmdb import TMDBClient, TMDBNotFound, TMDBResponseError
from apps.catalog.tmdb.schemas import TMDBGenre, TMDBMovie, TMDBProvider

logger = structlog.get_logger(__name__)


@dataclass
class SyncStats:
    """Counts reported by a sync step (and stored on SyncRun.stats)."""

    created: int = 0
    updated: int = 0
    failed: int = 0

    def __add__(self, other: "SyncStats") -> "SyncStats":
        return SyncStats(
            self.created + other.created,
            self.updated + other.updated,
            self.failed + other.failed,
        )

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


# Sync run tracking
#
# Every sync writes a SyncRun: admins see the history, and Day 6's nightly
# sync starts from the last successful run. Two shapes:
#
# - Synchronous work (genres, providers, an --inline import): `track_sync`
#   wraps it, ending the run as success, or failed with the error.
# - Fanned-out work (import_initial queues batches that finish later):
#   `start_run` opens it, every batch calls `record_batch`, the dispatcher
#   calls `set_batch_total` once all are queued, and whichever comes last
#   closes the run. A batch can finish before the total is known, so both
#   functions check for completion.


def _error_text(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def start_run(kind: str, **stats: Any) -> SyncRun:
    return SyncRun.objects.create(kind=kind, stats=SyncStats().as_dict() | stats)


def _finish(run: SyncRun, error: str = "") -> None:
    run.status = SyncRun.Status.FAILED if error or run.error else SyncRun.Status.SUCCESS
    run.error = run.error or error
    run.finished_at = timezone.now()
    # Failed runs too: whatever they managed to write is already committed.
    catalog_cache.forget_lists()


@contextmanager
def track_sync(kind: str) -> Iterator[SyncRun]:
    """Record the wrapped work as one SyncRun; put its counts in run.stats.

        with track_sync(SyncRun.Kind.GENRES) as run:
            run.stats = sync_something().as_dict()

    The error is saved and re-raised, so Celery still retries or fails the task.
    """
    run = start_run(kind)
    try:
        yield run
    except BaseException as error:
        _finish(run, _error_text(error))
        run.save()
        logger.warning("sync_run_failed", run_id=run.pk, kind=kind, error=run.error)
        raise
    _finish(run)
    run.save()
    logger.info("sync_run_finished", run_id=run.pk, kind=kind, **run.stats)


def _finish_if_complete(run: SyncRun) -> None:
    total = run.stats.get("batches")
    done = run.stats.get("batches_done", 0)
    if run.status == SyncRun.Status.RUNNING and total is not None and done >= total:
        _finish(run)
        logger.info("sync_run_finished", run_id=run.pk, kind=run.kind, **run.stats)


@transaction.atomic
def record_batch(run_id: int, stats: SyncStats, error: str = "") -> None:
    """Add one finished batch to its run (error: the batch gave up entirely)."""
    # Locked so two batches finishing at once don't overwrite each other.
    run = SyncRun.objects.select_for_update().get(pk=run_id)
    for key, value in stats.as_dict().items():
        run.stats[key] = run.stats.get(key, 0) + value
    run.stats["batches_done"] = run.stats.get("batches_done", 0) + 1
    if error and not run.error:
        run.error = error  # the first failure explains the rest
    _finish_if_complete(run)
    run.save()


@transaction.atomic
def add_run_stats(run_id: int, **stats: Any) -> None:
    """Merge extra figures into a run's stats (locked, like record_batch)."""
    run = SyncRun.objects.select_for_update().get(pk=run_id)
    run.stats |= stats
    run.save(update_fields=["stats"])


@transaction.atomic
def set_batch_total(run_id: int, total: int) -> None:
    run = SyncRun.objects.select_for_update().get(pk=run_id)
    run.stats["batches"] = total
    _finish_if_complete(run)
    run.save()


def fail_run(run_id: int, error: BaseException) -> None:
    """Close a fanned-out run whose dispatcher crashed before queueing all."""
    with transaction.atomic():
        run = SyncRun.objects.select_for_update().get(pk=run_id)
        if run.status == SyncRun.Status.RUNNING:
            _finish(run, _error_text(error))
            run.save()


# Genres and providers are shared by thousands of movies, and movie batches
# run in parallel. Two rules keep those transactions from deadlocking:
#
# 1. Movie syncs only *insert missing* rows (only_new=True, ON CONFLICT DO
#    NOTHING), which doesn't lock existing rows. Updating them (DO UPDATE)
#    would lock e.g. Netflix until the movie's transaction ends, so batches
#    would wait on each other, or deadlock when two lock A-then-B / B-then-A.
#    Names, logos and ranks are refreshed by sync_genres / sync_providers.
# 2. Rows are always written sorted by tmdb_id, so when two transactions do
#    insert the same new row they take locks in the same order.


def _save_genres(genres: Iterable[TMDBGenre], *, only_new: bool) -> SyncStats:
    by_id = {g.id: g for g in genres}
    existing = set(
        Genre.objects.filter(tmdb_id__in=by_id).values_list("tmdb_id", flat=True)
    )
    rows = [Genre(tmdb_id=g.id, name=g.name) for _, g in sorted(by_id.items())]
    if only_new:
        Genre.objects.bulk_create(rows, ignore_conflicts=True)
    else:
        Genre.objects.bulk_create(
            rows,
            update_conflicts=True,
            unique_fields=["tmdb_id"],
            update_fields=["name", "updated_at"],
        )
    new = len(by_id.keys() - existing)
    return SyncStats(created=new, updated=0 if only_new else len(existing))


def _save_providers(providers: Iterable[TMDBProvider], *, only_new: bool) -> SyncStats:
    by_id = {p.id: p for p in providers}
    existing = set(
        Provider.objects.filter(tmdb_id__in=by_id).values_list("tmdb_id", flat=True)
    )
    rows = [
        Provider(
            tmdb_id=p.id,
            name=p.name,
            logo_path=p.logo_path,
            display_priority=p.display_priority,
        )
        for _, p in sorted(by_id.items())
    ]
    if only_new:
        Provider.objects.bulk_create(rows, ignore_conflicts=True)
    else:
        Provider.objects.bulk_create(
            rows,
            update_conflicts=True,
            unique_fields=["tmdb_id"],
            update_fields=["name", "logo_path", "display_priority", "updated_at"],
        )
    new = len(by_id.keys() - existing)
    return SyncStats(created=new, updated=0 if only_new else len(existing))


def sync_genres(tmdb: TMDBClient) -> SyncStats:
    with track_sync(SyncRun.Kind.GENRES) as run:
        stats = _save_genres(tmdb.genres(), only_new=False)
        run.stats = stats.as_dict()
    return stats


def sync_providers(
    tmdb: TMDBClient, countries: Iterable[str] | None = None
) -> SyncStats:
    """Fetch the streaming services of every supported country and upsert them.

    TMDB ranks providers per country, but we keep one display_priority per
    provider: its best (lowest) rank in any supported country. Netflix, first
    in PL, then sorts before a service that is only big elsewhere.
    """
    countries = list(
        countries if countries is not None else settings.SUPPORTED_COUNTRIES
    )
    with track_sync(SyncRun.Kind.PROVIDERS) as run:
        best: dict[int, TMDBProvider] = {}
        for country in countries:
            for provider in tmdb.providers(country).providers:
                current = best.get(provider.id)
                if (
                    current is None
                    or provider.display_priority < current.display_priority
                ):
                    best[provider.id] = provider
        stats = _save_providers(best.values(), only_new=False)
        run.stats = stats.as_dict() | {"countries": len(countries)}
    return stats


def _vote_average(value: float) -> Decimal:
    # Our column holds one decimal place in 0..10; TMDB sends e.g. 8.373.
    return min(max(Decimal(str(round(value, 1))), Decimal(0)), Decimal(10))


@transaction.atomic
def upsert_movie(data: TMDBMovie, countries: Iterable[str]) -> bool:
    """Save one movie with its genres and availability. Returns True if new.

    Availability is replaced as a whole (delete + insert): TMDB sends the full
    current list, so anything missing from it is no longer available.
    """
    movie, created = Movie.objects.update_or_create(
        tmdb_id=data.id,
        defaults={
            "title": data.title,
            "original_title": data.original_title,
            "overview": data.overview,
            "release_date": data.release_date,
            "runtime": data.runtime,
            "original_language": data.original_language,
            "poster_path": data.poster_path,
            "backdrop_path": data.backdrop_path,
            "vote_average": _vote_average(data.vote_average),
            "vote_count": data.vote_count,
            "popularity": data.popularity,
            "adult": data.adult,
            "tmdb_synced_at": timezone.now(),
        },
    )

    # Genres and providers TMDB added since the last list sync; see the
    # locking note above _save_genres.
    _save_genres(data.genres, only_new=True)
    movie.genres.set(Genre.objects.filter(tmdb_id__in=[g.id for g in data.genres]))

    wanted = [
        (country, item)
        for country in countries
        for item in data.availability.get(country, ())
    ]
    _save_providers((item.provider for _, item in wanted), only_new=True)
    provider_pks = dict(
        Provider.objects.filter(
            tmdb_id__in={item.provider.id for _, item in wanted}
        ).values_list("tmdb_id", "pk")
    )
    rows = {
        (provider_pks[item.provider.id], country, item.kind) for country, item in wanted
    }
    movie.availability.all().delete()
    MovieAvailability.objects.bulk_create(
        MovieAvailability(movie=movie, provider_id=provider, country=country, kind=kind)
        for provider, country, kind in rows
    )
    if not created:  # a new movie has no cached card yet
        catalog_cache.forget_movies([movie.pk])
    return created


def refresh_movies(
    tmdb_ids: Iterable[int],
    tmdb: TMDBClient,
    countries: Iterable[str] | None = None,
) -> SyncStats:
    """Fetch each movie from TMDB and upsert it.

    One bad movie doesn't stop the batch: a movie TMDB no longer has (404) or
    sent garbage for is counted as failed and skipped. If TMDB itself is down
    (TMDBUnavailable) or the token is wrong (TMDBAuthError) the error is
    raised, because every following movie would fail the same way.
    """
    countries = list(
        countries if countries is not None else settings.SUPPORTED_COUNTRIES
    )
    stats = SyncStats()
    for tmdb_id in tmdb_ids:
        try:
            created = upsert_movie(tmdb.movie_details(tmdb_id), countries)
        except (TMDBNotFound, TMDBResponseError) as error:
            logger.warning("tmdb_movie_skipped", tmdb_id=tmdb_id, error=str(error))
            stats.failed += 1
            continue
        if created:
            stats.created += 1
        else:
            stats.updated += 1
    return stats


# TMDB's discover endpoint refuses pages above 500.
MAX_DISCOVER_PAGES = 500


def discover_popular_ids(
    tmdb: TMDBClient, pages: int, batch_size: int
) -> Iterator[list[int]]:
    """Yield the IDs of TMDB's most popular movies, `batch_size` at a time.

    Popularity changes while we page through the list, so a movie can move
    from page 3 to page 4 and show up twice; each ID is yielded only once.
    Stops early when TMDB has fewer pages than asked for.
    """
    if not 1 <= pages <= MAX_DISCOVER_PAGES:
        raise ValueError(f"pages must be between 1 and {MAX_DISCOVER_PAGES}.")
    seen: set[int] = set()
    batch: list[int] = []
    for page_number in range(1, pages + 1):
        page = tmdb.discover_movies(page=page_number)
        for movie in page.results:
            if movie.id in seen:
                continue
            seen.add(movie.id)
            batch.append(movie.id)
            if len(batch) == batch_size:
                yield batch
                batch = []
        if not page.has_next:
            break
    if batch:
        yield batch


# Nightly changes

# TMDB's /movie/changes accepts at most 14 days per request.
CHANGES_WINDOW_DAYS = 14
# How many IDs to look up in our catalog per query.
_LOOKUP_CHUNK = 1000


def changes_since() -> datetime.date:
    """First day the next changes sync must cover.

    The day the last *successful* changes sync or import started: an import
    refreshes everything it touches, so it is as good a starting point. The
    weekly popular import doesn't count: it only touches the top 500. A
    failed run doesn't count, so the next run covers its window again. With
    no successful run at all, look back one day.
    """
    last = (
        SyncRun.objects.filter(
            kind__in=[SyncRun.Kind.CHANGES, SyncRun.Kind.INITIAL],
            status=SyncRun.Status.SUCCESS,
        )
        .order_by("-started_at")
        .first()
    )
    if last is None:
        return timezone.localdate() - datetime.timedelta(days=1)
    return timezone.localtime(last.started_at).date()


def date_windows(
    start: datetime.date, end: datetime.date, days: int = CHANGES_WINDOW_DAYS
) -> Iterator[tuple[datetime.date, datetime.date]]:
    """Split start..end into back-to-back windows of at most `days` days.

    Both ends of a window count, as in TMDB's API: 1-14 Dec is 14 days.
    """
    while start <= end:
        window_end = min(start + datetime.timedelta(days=days - 1), end)
        yield start, window_end
        start = window_end + datetime.timedelta(days=1)


def changed_movie_ids(
    tmdb: TMDBClient, start: datetime.date, end: datetime.date
) -> set[int]:
    """IDs of every movie TMDB reports as changed between start and end."""
    changed: set[int] = set()
    for window_start, window_end in date_windows(start, end):
        page_number = 1
        while True:
            page = tmdb.changes(window_start, window_end, page=page_number)
            changed.update(page.results)
            if not page.has_next:
                break
            page_number += 1
    return changed


def in_catalog(tmdb_ids: Iterable[int]) -> list[int]:
    """The given IDs that are in our catalog, sorted.

    TMDB reports thousands of changes a day, mostly for movies we never
    imported; we only refresh ours (new movies come in via imports).
    """
    ids = sorted(tmdb_ids)
    found: list[int] = []
    for i in range(0, len(ids), _LOOKUP_CHUNK):
        chunk = ids[i : i + _LOOKUP_CHUNK]
        found += Movie.objects.filter(tmdb_id__in=chunk).values_list(
            "tmdb_id", flat=True
        )
    return sorted(found)
