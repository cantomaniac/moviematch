"""Shapes for GET /questionnaire/.

Several fields are called `label`. DRF collects declared fields separately, so
that works, but mypy sees them clash with the Field.label attribute that every
serializer inherits; hence the type: ignore on those lines.
"""

from typing import Any

from rest_framework import serializers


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
