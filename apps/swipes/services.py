"""Swipe and watchlist write operations, shared by the API and (later) the HTMX pages."""

import uuid
from typing import Any, NamedTuple

import structlog
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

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
    off again; "seen" marks a movie that stays there as watched, and changing
    that "seen" takes the mark back. All of it happens in one transaction, so
    it can't disagree. Once it commits, an update of the user's taste profile
    is queued.

    Safe under concurrent requests:
    an existing row is locked, and if two requests both try to create, the
    database's unique constraint lets one win and the other updates. Raises ValidationError for an unknown movie or decision, or a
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
    # What update_or_create does, but we also need the swipe as it was before.
    swipe, created = Swipe.objects.select_for_update().get_or_create(
        user=user, movie_id=movie_id, defaults=values
    )
    if not created:
        if swipe.decision == Decision.SEEN:
            _unmark_seen(swipe)
        for field, value in values.items():
            setattr(swipe, field, value)
        swipe.save(update_fields=[*values, "updated_at"])
    added = False
    if decision == Decision.LIKE:
        _, added = WatchlistItem.objects.get_or_create(
            user=user, movie_id=movie_id, defaults={"source": WatchlistSource.SOLO}
        )
    elif not created:
        _remove_liked(user, movie_id)
    if decision == Decision.SEEN:
        # Still there: a match, or added by hand. Keeps an earlier date.
        # The swipe's own time, so _unmark_seen can tell who made the mark.
        WatchlistItem.objects.filter(
            user=user, movie_id=movie_id, watched_at__isnull=True
        ).update(watched_at=swipe.updated_at, updated_at=swipe.updated_at)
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


def _unmark_seen(swipe: Swipe) -> None:
    """Take back the watched mark this "seen" swipe made, before it changes.

    A mark with any other time was made by hand, so it stays.
    """
    WatchlistItem.objects.filter(
        user_id=swipe.user_id, movie_id=swipe.movie_id, watched_at=swipe.updated_at
    ).update(watched_at=None, updated_at=timezone.now())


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


@transaction.atomic
def watchlist_set_watched(user: User, *, movie_id: int, watched: bool) -> WatchlistItem:
    """Mark a movie as watched, or as not watched after all.

    Marking it again keeps the first date. Raises WatchlistItem.DoesNotExist
    if it isn't on the user's watchlist.
    """
    # Locked, so a double tap can't overwrite the first date.
    item = WatchlistItem.objects.select_for_update().get(user=user, movie_id=movie_id)
    if watched != (item.watched_at is not None):
        item.watched_at = timezone.now() if watched else None
        item.save(update_fields=["watched_at", "updated_at"])
    return item


@transaction.atomic
def watchlist_remove(user: User, *, movie_id: int) -> bool:
    """Take a movie off the watchlist. Returns False if it wasn't there.

    The swipe stays: removing a movie you liked is not a change of taste. A
    watched movie that was never swiped is saved as seen, because once it's
    off the list nothing else would keep it out of new decks.
    """
    item = (
        WatchlistItem.objects.select_for_update()
        .filter(user=user, movie_id=movie_id)
        .first()
    )
    if item is None:
        return False
    if item.watched_at is not None:
        Swipe.objects.get_or_create(
            user=user, movie_id=movie_id, defaults={"decision": Decision.SEEN}
        )
    item.delete()
    return True
