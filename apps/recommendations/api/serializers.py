"""Shapes for the questionnaire and the deck endpoints.

Several fields are called `label`. DRF collects declared fields separately, so
that works, but mypy sees them clash with the Field.label attribute that every
serializer inherits; hence the type: ignore on those lines.
"""

from typing import Any

from rest_framework import serializers

from apps.catalog.api.serializers import MovieCardSerializer
from apps.recommendations.engine.moods import MOOD_CHOICES
from apps.recommendations.questionnaire import LANGUAGES, RUNTIMES, Era

RUNTIME_LIMITS = [option.max_runtime for option in RUNTIMES if option.max_runtime]
LANGUAGE_CHOICES = [(option.key, option.label) for option in LANGUAGES if option.key]


class MoodOptionSerializer(serializers.Serializer[Any]):
    key = serializers.CharField(help_text="Send this as `mood` to POST /decks/.")
    label = serializers.CharField()  # type: ignore[assignment]  # see module docstring
    description = serializers.CharField()


class EraOptionSerializer(serializers.Serializer[Any]):
    key = serializers.CharField(help_text="Send this as `era` to POST /decks/.")
    label = serializers.CharField()  # type: ignore[assignment]  # see module docstring
    year_min = serializers.IntegerField(allow_null=True, help_text="Inclusive.")
    year_max = serializers.IntegerField(allow_null=True, help_text="Inclusive.")


class RuntimeOptionSerializer(serializers.Serializer[Any]):
    max_runtime = serializers.IntegerField(
        allow_null=True,
        help_text="Minutes; send as `max_runtime` to POST /decks/. null = no limit.",
    )
    label = serializers.CharField()  # type: ignore[assignment]  # see module docstring


class LanguageOptionSerializer(serializers.Serializer[Any]):
    key = serializers.CharField(
        help_text="Send this as `language` to POST /decks/. Blank = any."
    )
    label = serializers.CharField()  # type: ignore[assignment]  # see module docstring


class QuestionnaireSerializer(serializers.Serializer[Any]):
    moods = MoodOptionSerializer(many=True)
    eras = EraOptionSerializer(many=True)
    runtimes = RuntimeOptionSerializer(many=True)
    languages = LanguageOptionSerializer(many=True)


# --- decks ---


class DeckCreateSerializer(serializers.Serializer[Any]):
    """The questionnaire's answers. Options come from GET /questionnaire/."""

    mood = serializers.ChoiceField(choices=MOOD_CHOICES)
    era = serializers.ChoiceField(choices=Era.choices, default=Era.ANY)
    max_runtime = serializers.ChoiceField(
        choices=RUNTIME_LIMITS,
        allow_null=True,
        default=None,
        help_text="Minutes, one of the questionnaire's runtimes. null = no limit.",
    )
    min_rating = serializers.DecimalField(
        max_digits=3,
        decimal_places=1,
        min_value=0,
        max_value=10,
        allow_null=True,
        default=None,
        help_text="TMDB rating out of 10. null = no minimum.",
    )
    only_my_services = serializers.BooleanField(
        default=False, help_text="Only movies on your services (PUT /me/services/)."
    )
    language = serializers.ChoiceField(
        choices=LANGUAGE_CHOICES,
        allow_blank=True,
        default="",
        help_text="Original language, one of the questionnaire's. Blank = any.",
    )


class CardSerializer(serializers.Serializer[Any]):
    movie = MovieCardSerializer()
    reasons = serializers.ListField(child=serializers.CharField())


class DeckCardsSerializer(serializers.Serializer[Any]):
    cards = CardSerializer(many=True)
    remaining = serializers.IntegerField(help_text="Cards left after these.")


class DeckSerializer(serializers.Serializer[Any]):
    # Not a DeckCardsSerializer subclass: inherited fields come first, which
    # would put the deck's ID below all of its cards.
    id = serializers.UUIDField()
    size = serializers.IntegerField(help_text="Cards in the whole deck (up to 30).")
    cards = CardSerializer(many=True)
    remaining = serializers.IntegerField(help_text="Cards left after these.")
