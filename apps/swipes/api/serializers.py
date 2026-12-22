from typing import Any

from rest_framework import serializers

from apps.swipes.models import Decision, Swipe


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


class SwipeSerializer(serializers.ModelSerializer[Swipe]):
    movie_id = serializers.IntegerField()
    deck_id = serializers.UUIDField(
        allow_null=True,
        help_text="null if no deck was sent, or the movie isn't in it.",
    )

    class Meta:
        model = Swipe
        fields = ("movie_id", "decision", "deck_id")
