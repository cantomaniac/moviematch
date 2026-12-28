"""Taste: what a user's swipes say about each genre (spec §8.3).

Each like counts +1 and each skip -0.5 for every genre of the movie. A skip
is the weaker signal: it often means "not tonight" rather than "I don't like
these". Movies marked as seen don't count either way.

A genre's weight is the average of those, with two corrections:

- Time decay: a swipe loses half its say every 90 days, so tastes can change.
- Caution: PRIOR neutral swipes are mixed in, so one like doesn't turn into a
  strong preference. 1 like gives 0.17, 5 give 0.5, 10 give 0.67.

Pure functions with no database access: the service passes the data in.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

LIKE = 1.0
SKIP = -0.5
HALF_LIFE_DAYS = 90.0
PRIOR = 5.0


@dataclass(frozen=True)
class GenreSignal:
    """One like or skip, for one genre of the movie."""

    genre_id: int  # TMDB's
    liked: bool
    age_days: float


def decay(age_days: float) -> float:
    """How much a swipe of this age still counts, from 1 down to 0."""
    return float(0.5 ** (max(age_days, 0.0) / HALF_LIFE_DAYS))


def genre_weights(signals: Iterable[GenreSignal]) -> dict[int, float]:
    """The user's weight for every genre they've swiped, within -0.5 to 1."""
    total: defaultdict[int, float] = defaultdict(float)
    count: defaultdict[int, float] = defaultdict(float)
    for signal in signals:
        say = decay(signal.age_days)
        total[signal.genre_id] += say * (LIKE if signal.liked else SKIP)
        count[signal.genre_id] += say
    return {
        genre_id: round(total[genre_id] / (count[genre_id] + PRIOR), 3)
        for genre_id in sorted(total)
    }
