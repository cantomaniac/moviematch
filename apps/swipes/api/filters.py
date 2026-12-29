"""Query parameters for GET /watchlist/.

Several values of one filter are a comma-separated list and mean "any of
these" (`?genre=1,2`); different filters are combined (`?genre=1&watched=false`).
"""

from typing import Any

import django_filters
from django import forms
from django.db.models import Exists, OuterRef, QuerySet

from apps.catalog.models import Genre, Movie
from apps.swipes.models import WatchlistItem, WatchlistSource


class CommaSeparated(forms.SelectMultiple):
    """Reads `?genre=1,2` as a list. `?genre=1&genre=2` works too, rather than
    quietly using only the last one."""

    def value_from_datadict(self, data: Any, files: Any, name: str) -> list[str]:
        values = ",".join(data.getlist(name)).split(",")
        return [value.strip() for value in values if value.strip()]


class WatchlistFilter(django_filters.FilterSet):
    # A choice, not a BooleanFilter: that one ignores values it doesn't know,
    # so a typo would quietly return the whole list.
    watched = django_filters.ChoiceFilter(
        method="filter_watched",
        choices=(("true", "Watched"), ("false", "Still to watch")),
        help_text="Leave out for both.",
    )
    source = django_filters.MultipleChoiceFilter(
        choices=WatchlistSource.choices,
        widget=CommaSeparated,
        distinct=False,  # no join, so no duplicates to remove
    )
    genre = django_filters.ModelMultipleChoiceFilter(
        method="filter_genre",
        queryset=Genre.objects.all(),
        widget=CommaSeparated,
    )

    class Meta:
        model = WatchlistItem
        fields: tuple[str, ...] = ()  # every filter is declared above

    def filter_watched(
        self, queryset: QuerySet[WatchlistItem], name: str, value: str
    ) -> Any:
        return queryset.filter(watched_at__isnull=value == "false")

    def filter_genre(
        self, queryset: QuerySet[WatchlistItem], name: str, value: Any
    ) -> Any:
        if not value:
            return queryset
        # Exists instead of a join: a movie with two of the genres shows once.
        return queryset.filter(
            Exists(
                Movie.genres.through.objects.filter(
                    movie=OuterRef("movie_id"), genre__in=value
                )
            )
        )
