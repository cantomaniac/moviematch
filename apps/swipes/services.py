"""Swipe write operations, shared by the API and (later) the HTMX pages."""

import uuid
from typing import Any

import structlog
from django.core.exceptions import ValidationError

from apps.catalog.models import Movie
from apps.recommendations.cache import cached_deck
from apps.recommendations.models import DeckRequest
from apps.swipes.models import Decision, Swipe
from apps.users.models import User

logger = structlog.get_logger(__name__)


def swipe_record(
    user: User,
    *,
    movie_id: int,
    decision: Decision | str,
    deck_id: uuid.UUID | None = None,
) -> tuple[Swipe, bool]:
    """Record a solo swipe; swiping the same movie again updates it (BR-1).

    Returns the swipe and whether it's new. Safe under concurrent requests:
    update_or_create locks an existing row, and if two requests both try to
    create, the database's unique constraint lets one win and the other
    updates. Raises ValidationError for an unknown movie or decision, or a
    deck that isn't the user's.

    The deck is only for analytics, so it never blocks a swipe: a movie that
    isn't in it is saved without the link (and logged), and a swipe changed
    later without a deck (from the watchlist, say) keeps the one it came from.
    """
    # The API's serializer checks this too, but the HTMX pages call us directly.
    if decision not in Decision.values:
        raise ValidationError({"decision": ["Unknown decision."]})
    if not Movie.objects.visible().filter(pk=movie_id).exists():
        raise ValidationError({"movie_id": ["Unknown movie."]})
    values: dict[str, Any] = {"decision": decision}
    if deck_id is not None:
        deck = DeckRequest.objects.filter(pk=deck_id, user=user).first()
        if deck is None:
            raise ValidationError({"deck_id": ["Unknown deck."]})
        if _may_be_in_deck(deck, movie_id):
            values["deck"] = deck
        else:
            # Shouldn't happen in our own pages: a bug, or a hand-made request.
            # The log line also carries the request ID.
            logger.warning(
                "swipe_not_in_deck",
                user_id=user.pk,
                movie_id=movie_id,
                decision=str(decision),
                deck_id=str(deck.pk),
                deck_created_at=deck.created_at.isoformat(),
            )
    return Swipe.objects.update_or_create(user=user, movie_id=movie_id, defaults=values)


def _may_be_in_deck(deck: DeckRequest, movie_id: int) -> bool:
    """False if the deck certainly doesn't have this movie.

    An expired deck gets the benefit of the doubt: rebuilding it to check
    would make the swipe wait for the candidate query.
    """
    cards = cached_deck(deck.pk)
    return cards is None or any(card_id == movie_id for card_id, _ in cards)
