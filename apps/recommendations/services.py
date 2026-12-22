"""Recommendation write operations, shared by the API and (later) the HTMX pages."""

from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.recommendations.models import DeckRequest
from apps.recommendations.questionnaire import Era
from apps.users.models import User


def deck_create(
    user: User,
    *,
    mood: str,
    era: str = Era.ANY,
    max_runtime: int | None = None,
    min_rating: Decimal | None = None,
    only_my_services: bool = False,
    language: str = "",
) -> DeckRequest:
    """Save one set of questionnaire answers as a DeckRequest.

    Raises django.core.exceptions.ValidationError with field errors, including
    when "only my services" is asked for but the user hasn't picked any: that
    deck would always be empty.
    """
    if only_my_services and not user.streaming_services.exists():
        raise ValidationError(
            {
                "only_my_services": [
                    "Pick your streaming services first (PUT /me/services/)."
                ]
            }
        )
    deck = DeckRequest(
        user=user,
        mood=mood,
        era=era,
        max_runtime=max_runtime,
        min_rating=min_rating,
        only_my_services=only_my_services,
        language=language,
    )
    # Field checks (choices, ranges) only. The DB constraints run on INSERT
    # anyway; checking them here first cost 13 extra queries per deck.
    deck.full_clean(exclude=["user"], validate_unique=False, validate_constraints=False)
    deck.save()
    return deck
