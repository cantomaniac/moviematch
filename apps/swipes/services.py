"""Swipe and watchlist write operations, shared by the API and (later) the HTMX pages."""

import uuid
from typing import Any, NamedTuple

import structlog
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.catalog.models import Movie
from apps.recommendations.cache import cached_deck
from apps.recommendations.models import DeckRequest
from apps.recommendations.tasks import queue_taste_update
from apps.swipes.models import Decision, Swipe, WatchlistItem, WatchlistSource
from apps.users.models import User

logger = structlog.get_logger(__name__)


class SwipeResult(NamedTuple):
    swipe: Swipe
    created: bool  # False when an earlier swipe was updated
    added_to_watchlist: bool


@transaction.atomic
def swipe_record(
    user: User,
    *,
    movie_id: int,
    decision: Decision | str,
    deck_id: uuid.UUID | None = None,
) -> SwipeResult:
    """Record a solo swipe; swiping the same movie again updates it (BR-1).

    A like also puts the movie on the watchlist; changing that like takes it
    off again. Both happen in one transaction, so they can't disagree. Once
    it commits, an update of the user's taste profile is queued.

    Safe under concurrent requests:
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
    swipe, created = Swipe.objects.update_or_create(
        user=user, movie_id=movie_id, defaults=values
    )
    added = False
    if decision == Decision.LIKE:
        _, added = WatchlistItem.objects.get_or_create(
            user=user, movie_id=movie_id, defaults={"source": WatchlistSource.SOLO}
        )
    elif not created:
        _remove_liked(user, movie_id)
    # robust: the swipe is saved, so a failure to queue is logged, not raised.
    transaction.on_commit(lambda: queue_taste_update(user.pk), robust=True)
    return SwipeResult(swipe, created, added)


def _may_be_in_deck(deck: DeckRequest, movie_id: int) -> bool:
    """False if the deck certainly doesn't have this movie.

    An expired deck gets the benefit of the doubt: rebuilding it to check
    would make the swipe wait for the candidate query.
    """
    cards = cached_deck(deck.pk)
    return cards is None or any(card_id == movie_id for card_id, _ in cards)


def _remove_liked(user: User, movie_id: int) -> None:
    """Take a movie off the watchlist if only a solo like put it there.

    Matches, collection picks and movies added by hand stay, and so do movies
    already marked as watched: that's the user's history, not a plan.
    """
    WatchlistItem.objects.filter(
        user=user,
        movie_id=movie_id,
        source=WatchlistSource.SOLO,
        watched_at__isnull=True,
    ).delete()


def watchlist_add(user: User, *, movie_id: int) -> tuple[WatchlistItem, bool]:
    """Put a movie on the watchlist by hand. Returns (item, created).

    A movie that's already there is left as it was. Raises ValidationError
    for an unknown movie.
    """
    if not Movie.objects.visible().filter(pk=movie_id).exists():
        raise ValidationError({"movie_id": ["Unknown movie."]})
    return WatchlistItem.objects.get_or_create(
        user=user, movie_id=movie_id, defaults={"source": WatchlistSource.MANUAL}
    )
