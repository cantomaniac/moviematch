"""What the user asked for: one saved set of questionnaire answers (spec §6.6).

The engine reads a DeckRequest to build the deck of movies, and swipes
point back at it for analytics. Its ID shows up in URLs (/decks/{id}/), so it
is a random UUID rather than a guessable 1, 2, 3.
"""

import uuid
from typing import ClassVar

from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel
from apps.recommendations.engine.moods import MOOD_CHOICES
from apps.recommendations.questionnaire import Era


class DeckRequest(TimeStampedModel):
    # uuid4 for now; switch the default to uuid.uuid7 once we are on Python 3.14.
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="deck_requests",
        # The (user, -created_at) index below covers lookups by user.
        db_index=False,
    )
    mood = models.CharField(max_length=20, choices=MOOD_CHOICES)
    era = models.CharField(max_length=10, choices=Era.choices, default=Era.ANY)
    max_runtime = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Minutes. Empty means no limit."
    )
    min_rating = models.DecimalField(
        max_digits=3,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="TMDB rating, 0 to 10. Empty means no minimum.",
    )
    only_my_services = models.BooleanField(
        default=False, help_text="Only movies on the user's streaming services."
    )
    # Blank rather than NULL, the Django way for text: "" means any language.
    language = models.CharField(
        max_length=8, blank=True, help_text="Original language code, e.g. 'en'."
    )
    # A copy, not a lookup: the profile changes as the user swipes, but a deck
    # rebuilt after its cache expires must come out in the same order.
    genre_weights = models.JSONField(
        default=dict,
        blank=True,
        help_text="The user's taste when the deck was made: TMDB genre ID -> weight.",
    )

    # Copies for the same reason: with the user's current settings, dropping a
    # service would empty a deck that's half swiped.
    country = models.CharField(
        max_length=2, blank=True, help_text="Where the user was when it was made."
    )
    service_ids = models.JSONField(
        default=list,
        blank=True,
        help_text="IDs of the user's streaming services when it was made.",
    )

    class Meta:
        ordering = ("-created_at",)
        indexes: ClassVar[list[models.Index]] = [
            # "My recent decks", newest first.
            models.Index(
                fields=["user", "-created_at"], name="rec_deckrequest_user_new_idx"
            ),
        ]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(mood__in=[key for key, _ in MOOD_CHOICES]),
                name="rec_deckrequest_mood_valid",
                violation_error_message="Unknown mood.",
            ),
            models.CheckConstraint(
                condition=models.Q(era__in=Era.values),
                name="rec_deckrequest_era_valid",
                violation_error_message="Unknown era.",
            ),
            models.CheckConstraint(
                condition=models.Q(max_runtime__isnull=True)
                | models.Q(max_runtime__gt=0),
                name="rec_deckrequest_max_runtime_positive",
                violation_error_message="max_runtime must be more than 0 minutes.",
            ),
            models.CheckConstraint(
                condition=models.Q(min_rating__isnull=True)
                | models.Q(min_rating__gte=0, min_rating__lte=10),
                name="rec_deckrequest_min_rating_0_10",
                violation_error_message="min_rating must be between 0 and 10.",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_mood_display()} deck for {self.user}"


class TasteProfile(models.Model):
    """What a user's swipes say about their taste (spec §6.6).

    Derived data: it's recomputed from all swipes by a Celery task, so it can
    be deleted at any time. A user without one simply gets no taste boost.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="taste_profile",
    )
    genre_weights = models.JSONField(
        default=dict,
        help_text="TMDB genre ID -> weight, from -0.5 (avoids) to 1 (loves).",
    )
    swipe_count = models.PositiveIntegerField(default=0)
    computed_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"{self.user}'s taste"
