"""Recommendation write operations, shared by the API and (later) the HTMX pages."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.catalog.selectors import user_country
from apps.recommendations.engine import taste
from apps.recommendations.models import DeckRequest, TasteProfile
from apps.recommendations.questionnaire import Era
from apps.recommendations.selectors import taste_weights
from apps.swipes.models import Decision, Swipe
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
    """Save one set of questionnaire answers as a DeckRequest, with the user's
    taste, country and services at this moment.

    Raises django.core.exceptions.ValidationError with field errors, including
    when "only my services" is asked for but the user hasn't picked any: that
    deck would always be empty.
    """
    service_ids = list(user.streaming_services.values_list("id", flat=True))
    if only_my_services and not service_ids:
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
        genre_weights=taste_weights(user),
        country=user_country(user),
        service_ids=service_ids,
    )
    # Field checks (choices, ranges) only. The DB constraints run on INSERT
    # anyway; checking them here first cost 13 extra queries per deck.
    deck.full_clean(exclude=["user"], validate_unique=False, validate_constraints=False)
    deck.save()
    return deck


def taste_profile_update(user_id: int) -> TasteProfile | None:
    """Recompute the user's taste from all their swipes (safe to repeat).

    Returns None if the user was deleted before the task ran.
    """
    if not User.objects.filter(pk=user_id).exists():
        return None
    now = timezone.now()
    swipes = Swipe.objects.filter(user_id=user_id)
    # One row per swipe and genre; a movie without genres says nothing.
    rows = swipes.filter(
        decision__in=(Decision.LIKE, Decision.SKIP), movie__genres__isnull=False
    ).values_list("movie__genres__tmdb_id", "decision", "updated_at")
    weights = taste.genre_weights(
        taste.GenreSignal(
            genre_id=genre_id,
            liked=decision == Decision.LIKE,
            age_days=(now - swiped_at).total_seconds() / 86_400,
        )
        for genre_id, decision, swiped_at in rows.order_by()
    )
    profile, _ = TasteProfile.objects.update_or_create(
        user_id=user_id,
        defaults={
            # JSON object keys are strings
            "genre_weights": {str(genre): weight for genre, weight in weights.items()},
            "swipe_count": swipes.count(),
            "computed_at": now,
        },
    )
    return profile
