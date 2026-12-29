"""Read queries for the catalog. Views use these instead of building querysets,
so the prefetching that keeps query counts flat lives in one place.
"""

from collections.abc import Iterable

from django.conf import settings
from django.db.models import Avg, Exists, OuterRef, Prefetch, QuerySet

from apps.catalog import cache as catalog_cache
from apps.catalog.models import (
    AvailabilityKind,
    Genre,
    Movie,
    MovieAvailability,
    Provider,
)

# Kinds that count as "you can watch it on this service" without paying per
# movie. Rent and buy are listed on the detail page but not used as filters:
# nearly every movie is for rent somewhere, so the filter would mean nothing.
STREAMABLE_KINDS = (
    AvailabilityKind.FLATRATE,
    AvailabilityKind.FREE,
    AvailabilityKind.ADS,
)


def user_country(user: object) -> str:
    """The user's profile country, or DEFAULT_COUNTRY if they haven't set one."""
    return getattr(user, "country", "") or settings.DEFAULT_COUNTRY


def movie_list() -> QuerySet[Movie]:
    """Visible movies with their genres prefetched (2 queries for any page)."""
    return Movie.objects.visible().prefetch_related(
        Prefetch("genres", queryset=Genre.objects.only("id", "name"))
    )


def movie_detail(country: str) -> QuerySet[Movie]:
    """Visible movies with genres and *this country's* availability prefetched."""
    availability = (
        MovieAvailability.objects.filter(country=country)
        .select_related("provider")
        .order_by("provider__display_priority", "provider__name", "kind")
    )
    return movie_list().prefetch_related(
        Prefetch("availability", queryset=availability, to_attr="local_availability")
    )


def streams_on(provider_id: int, country: str) -> Exists:
    """Condition: the movie is streamable on this provider in this country."""
    return Exists(
        MovieAvailability.objects.filter(
            movie=OuterRef("pk"),
            provider_id=provider_id,
            country=country,
            kind__in=STREAMABLE_KINDS,
        )
    )


def user_streams(
    country: str, providers: Iterable[int] | QuerySet[Provider]
) -> QuerySet[MovieAvailability]:
    """Where movies stream on these services in this country, in display order.

    Prefetch it with to_attr="user_streams", which MovieCardSerializer reads.
    """
    return (
        MovieAvailability.objects.filter(
            country=country, kind__in=STREAMABLE_KINDS, provider__in=providers
        )
        .select_related("provider")
        .order_by("provider__display_priority", "provider__name")
    )


def has_genre(genre_id: int) -> Exists:
    """Condition: the movie has this genre. Exists instead of a join, so a
    movie never appears twice and no DISTINCT is needed."""
    return Exists(
        Movie.genres.through.objects.filter(movie=OuterRef("pk"), genre_id=genre_id)
    )


def genre_list() -> QuerySet[Genre]:
    return Genre.objects.all()


def providers_in(country: str) -> QuerySet[Provider]:
    """Providers that stream at least one movie in the country, best first."""
    return Provider.objects.filter(
        Exists(
            MovieAvailability.objects.filter(
                provider=OuterRef("pk"), country=country, kind__in=STREAMABLE_KINDS
            )
        )
    )


# Used for C only while the catalog is empty (TMDB's long-run average).
FALLBACK_MEAN_RATING = 6.5


def mean_rating() -> float:
    """C in the Bayesian rating: the average TMDB rating of visible movies
    that have votes. Cached for 24h; any sync run clears it (spec §8.4).
    """

    def build() -> float:
        mean = (
            Movie.objects.visible()
            .filter(vote_count__gt=0)
            .aggregate(mean=Avg("vote_average"))["mean"]
        )
        return FALLBACK_MEAN_RATING if mean is None else float(mean)

    return float(catalog_cache.remember(catalog_cache.MEAN_RATING_KEY, build))
