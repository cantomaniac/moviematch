"""Watchlist read queries, shared by the API and (later) the HTMX pages."""

from django.db.models import Prefetch, QuerySet

from apps.catalog.models import Genre
from apps.catalog.selectors import user_country, user_streams
from apps.swipes.models import WatchlistItem
from apps.users.models import User


def _card_data(user: User) -> tuple[Prefetch, ...]:
    """What a movie card shows: genres, and where it streams on the user's
    services (one query each)."""
    return (
        Prefetch("movie__genres", queryset=Genre.objects.only("id", "name")),
        Prefetch(
            "movie__availability",
            queryset=user_streams(user_country(user), user.streaming_services.all()),
            to_attr="user_streams",
        ),
    )


def watchlist(user: User) -> QuerySet[WatchlistItem]:
    """The user's watchlist with full movie cards (3 queries for any page)."""
    return (
        WatchlistItem.objects.filter(user=user, movie__adult=False)
        .select_related("movie")
        .prefetch_related(*_card_data(user))
    )
