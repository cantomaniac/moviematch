"""Swipes: what a user decided about a movie (spec §6.5).

A swipe is the user's answer to one card: like (it goes on the watchlist),
skip, or "seen it". A movie the user has swiped never comes back in their
solo decks (US-3.3), and swipes are what the taste profile learns from.
"""

from typing import ClassVar

from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class Decision(models.TextChoices):
    LIKE = "like", "Like"
    SKIP = "skip", "Skip"
    SEEN = "seen", "Already seen"


class Swipe(TimeStampedModel):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="swipes",
        # The (user, movie) unique constraint and the (user, -updated_at)
        # index both start with user, so a separate index would be waste.
        db_index=False,
    )
    movie = models.ForeignKey(
        "catalog.Movie", on_delete=models.CASCADE, related_name="swipes"
    )
    # The deck the swipe came from, for analytics. A deck can be deleted
    # (old decks get purged) without losing the swipes that taught us taste.
    deck = models.ForeignKey(
        "recommendations.DeckRequest",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="swipes",
    )
    decision = models.CharField(max_length=4, choices=Decision)

    class Meta:
        ordering = ("-updated_at",)
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # BR-1: one solo swipe per movie; a second swipe updates the first.
            # Together mode adds a nullable `session` FK, and this becomes
            # UniqueConstraint(user, movie, session, nulls_distinct=False):
            # without nulls_distinct=False PostgreSQL treats every NULL session
            # as different and would allow duplicate solo swipes again.
            models.UniqueConstraint(
                fields=["user", "movie"], name="swipes_swipe_one_per_movie"
            ),
            models.CheckConstraint(
                condition=models.Q(decision__in=Decision.values),
                name="swipes_swipe_decision_valid",
                violation_error_message="Unknown decision.",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            # Swipe history and "undo my last swipe", newest first.
            models.Index(
                fields=["user", "-updated_at"], name="swipes_swipe_user_recent_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user} {self.get_decision_display().lower()}: {self.movie}"
