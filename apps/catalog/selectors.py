"""Read queries for the catalog. Views use these instead of building querysets,
so the prefetching that keeps query counts flat lives in one place.
"""

from django.conf import settings
from django.db.models import Exists, OuterRef, Prefetch, QuerySet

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
