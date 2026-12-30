"""The deck cache: each deck's order and reasons, kept in Redis for 2 hours
(spec §5.4 and §8.4).

Building a deck runs the candidate query; reading the next cards shouldn't.
So POST /decks/ stores the finished order, and GET /cards/ only loads the
few movies it shows. Nothing clears these keys: a deck is temporary, and if
one expires mid-swipe it's rebuilt in the same order (its shuffle is seeded
from its ID). One exception: a movie taken off the watchlist since then can
appear in it.

Values are plain lists of IDs and strings, not model instances, so they
still load after a deploy changes the code.
"""

import uuid
from collections.abc import Sequence

from django.core.cache import cache

TTL = 2 * 60 * 60  # seconds

# One card as cached: the movie's ID and its reasons.
CardRef = tuple[int, tuple[str, ...]]


def deck_key(deck_id: uuid.UUID) -> str:
    return f"deck:{deck_id}"


def remember_deck(deck_id: uuid.UUID, cards: Sequence[CardRef]) -> None:
    cache.set(
        deck_key(deck_id),
        [[movie_id, list(reasons)] for movie_id, reasons in cards],
        TTL,
    )


def cached_deck(deck_id: uuid.UUID) -> list[CardRef] | None:
    """The cached order, or None if it was never stored or has expired."""
    stored = cache.get(deck_key(deck_id))
    if stored is None:
        return None
    return [(int(movie_id), tuple(reasons)) for movie_id, reasons in stored]
