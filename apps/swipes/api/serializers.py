from typing import Any

from rest_framework import serializers

from apps.catalog.api.serializers import MovieCardSerializer
from apps.swipes.models import Decision, WatchlistItem


class SwipeCreateSerializer(serializers.Serializer[Any]):
    movie_id = serializers.IntegerField(min_value=1)
    decision = serializers.ChoiceField(choices=Decision.choices)
    deck_id = serializers.UUIDField(
        required=False,
        allow_null=True,
        default=None,
        help_text="The deck the card came from (optional, for analytics). "
        "Without it, a swipe you change keeps its deck.",
    )


class SwipeSerializer(serializers.Serializer[Any]):
    """A services.SwipeResult."""

    movie_id = serializers.IntegerField(source="swipe.movie_id")
    decision = serializers.ChoiceField(
        source="swipe.decision", choices=Decision.choices
    )
    deck_id = serializers.UUIDField(
        source="swipe.deck_id",
        allow_null=True,
        help_text="null if no deck was sent, or the movie isn't in it.",
    )
    added_to_watchlist = serializers.BooleanField(
        help_text="True when this swipe put the movie on your watchlist; false "
        "if it was already there."
    )


class WatchlistItemSerializer(serializers.ModelSerializer[WatchlistItem]):
    movie = MovieCardSerializer()
    added_at = serializers.DateTimeField(source="created_at")

    class Meta:
        model = WatchlistItem
        fields = ("movie", "source", "added_at", "watched_at")


class WatchlistAddSerializer(serializers.Serializer[Any]):
    movie_id = serializers.IntegerField(min_value=1)


class WatchlistUpdateSerializer(serializers.Serializer[Any]):
    watched = serializers.BooleanField()
