"""Write operations on the catalog: copying TMDB data into our tables.

Every function here is idempotent: running it twice with the same TMDB data
leaves the database exactly as running it once (upserts keyed on `tmdb_id`).
The TMDB client is passed in, so callers decide its lifetime and tests can
fake TMDB.
"""

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from decimal import Decimal

import structlog
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.catalog.models import Genre, Movie, MovieAvailability, Provider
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


def _upsert_genres(genres: Iterable[TMDBGenre]) -> SyncStats:
    by_id = {g.id: g for g in genres}
    existing = set(
        Genre.objects.filter(tmdb_id__in=by_id).values_list("tmdb_id", flat=True)
    )
    Genre.objects.bulk_create(
        [Genre(tmdb_id=g.id, name=g.name) for g in by_id.values()],
        update_conflicts=True,
        unique_fields=["tmdb_id"],
        update_fields=["name", "updated_at"],
    )
    return SyncStats(created=len(by_id.keys() - existing), updated=len(existing))


def _upsert_providers(
    providers: Iterable[TMDBProvider], *, update_priority: bool = False
) -> SyncStats:
    """Add providers and keep names and logos fresh.

    Movie syncs leave display_priority alone on update (update_priority=False):
    the per-movie lists only carry TMDB's global priority, while
    `sync_providers` computes a better one from the per-country lists.
    """
    by_id = {p.id: p for p in providers}
    existing = set(
        Provider.objects.filter(tmdb_id__in=by_id).values_list("tmdb_id", flat=True)
    )
    update_fields = ["name", "logo_path", "updated_at"]
    if update_priority:
        update_fields.append("display_priority")
    Provider.objects.bulk_create(
        [
            Provider(
                tmdb_id=p.id,
                name=p.name,
                logo_path=p.logo_path,
                display_priority=p.display_priority,
            )
            for p in by_id.values()
        ],
        update_conflicts=True,
        unique_fields=["tmdb_id"],
        update_fields=update_fields,
    )
    return SyncStats(created=len(by_id.keys() - existing), updated=len(existing))


def sync_genres(tmdb: TMDBClient) -> SyncStats:
    stats = _upsert_genres(tmdb.genres())
    logger.info("tmdb_genres_synced", **stats.as_dict())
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
    best: dict[int, TMDBProvider] = {}
    for country in countries:
        for provider in tmdb.providers(country).providers:
            current = best.get(provider.id)
            if current is None or provider.display_priority < current.display_priority:
                best[provider.id] = provider
    stats = _upsert_providers(best.values(), update_priority=True)
    logger.info("tmdb_providers_synced", countries=countries, **stats.as_dict())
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

    if data.genres:
        _upsert_genres(data.genres)
    movie.genres.set(Genre.objects.filter(tmdb_id__in=[g.id for g in data.genres]))

    wanted = [
        (country, item)
        for country in countries
        for item in data.availability.get(country, ())
    ]
    _upsert_providers(item.provider for _, item in wanted)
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
