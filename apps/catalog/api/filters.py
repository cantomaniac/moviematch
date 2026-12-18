"""Query parameters for GET /movies/ (spec §7.2)."""

import datetime
from typing import Any

import django_filters
from django.db.models import QuerySet

from apps.catalog import selectors
from apps.catalog.models import Movie


class MovieFilter(django_filters.FilterSet):
    genre = django_filters.NumberFilter(
        method="filter_genre", help_text="Genre ID, from GET /genres/."
    )
    provider = django_filters.NumberFilter(
        method="filter_provider",
        help_text=(
            "Provider ID, from GET /providers/. Keeps movies you can stream "
            "there (subscription, free or with ads) in your profile's country."
        ),
    )
    # Bounds turn nonsense into a 400 instead of a crash (year 0 isn't a date).
    year_min = django_filters.NumberFilter(
        method="filter_year_min",
        min_value=1870,
        max_value=2100,
        help_text="Released in or after this year.",
    )
    year_max = django_filters.NumberFilter(
        method="filter_year_max",
        min_value=1870,
        max_value=2100,
        help_text="Released in or before this year.",
    )
    min_rating = django_filters.NumberFilter(
        field_name="vote_average",
        lookup_expr="gte",
        min_value=0,
        max_value=10,
        help_text="TMDB rating, 0-10.",
    )
    max_runtime = django_filters.NumberFilter(
        field_name="runtime", lookup_expr="lte", min_value=1, help_text="Minutes."
    )

    class Meta:
        model = Movie
        fields: tuple[str, ...] = ()  # every filter is declared above

    def filter_genre(self, queryset: QuerySet[Movie], name: str, value: Any) -> Any:
        return queryset.filter(selectors.has_genre(int(value)))

    def filter_provider(self, queryset: QuerySet[Movie], name: str, value: Any) -> Any:
        country = selectors.user_country(self.request.user)
        return queryset.filter(selectors.streams_on(int(value), country))

    # Compare with dates, not release_date__year: a range on the column itself
    # can use the release_date index; extracting the year can't.
    def filter_year_min(self, queryset: QuerySet[Movie], name: str, value: Any) -> Any:
        return queryset.filter(release_date__gte=datetime.date(int(value), 1, 1))

    def filter_year_max(self, queryset: QuerySet[Movie], name: str, value: Any) -> Any:
        return queryset.filter(release_date__lte=datetime.date(int(value), 12, 31))
