"""The base score: how good a pick a movie is for this mood (spec §8.3).

    base = 0.5 · mood + 0.4 · quality + 0.1 · popularity

Each part runs on its own scale (see the functions below), so the weights say
how much each part matters. These are pure functions: the candidate query
computes the same numbers in SQL to rank the whole catalog, and its tests
check that the two agree. This module is the readable reference.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass

from apps.recommendations.engine.moods import Mood

# --- quality: the Bayesian rating ---

# Votes a movie needs before its own rating counts as much as the average.
# Fewer votes pull the rating toward the catalog mean (spec §8.3: m = 500).
BAYES_MIN_VOTES = 500

# The rating range that quality is spread across. On the real catalog the
# Bayesian ratings of movies with 200+ votes run from 5.46 (1st percentile) to
# 8.31 (99th). Dividing by 10 instead would squeeze quality into a narrow band
# where popularity outweighs it.
RATING_FLOOR = 5.5  # this and below scores 0
RATING_CEILING = 8.5  # this and above scores 1

# --- popularity ---

# TMDB popularity at which the popularity part reaches 1.0. TMDB's scale has
# no upper bound (the catalog's median is about 7, the 99th percentile 46, the
# top 1,600), and a log keeps one viral release from flattening the rest.
POPULARITY_CAP = 100.0

# --- mood ---

# The mood fit that counts as a full match: two strongly matching genres, such
# as comedy and family for "cozy". One matching genre alone scores half.
# Unwanted genres are not divided (see mood_score).
MOOD_FULL_FIT = 2.0

# --- weights of the three parts ---

MOOD_WEIGHT = 0.5
QUALITY_WEIGHT = 0.4
POPULARITY_WEIGHT = 0.1


def bayesian_rating(
    rating: float, votes: int, mean: float, min_votes: int = BAYES_MIN_VOTES
) -> float:
    """The IMDb formula: a rating trusted in proportion to its vote count.

    (v / (v + m)) · R + (m / (v + m)) · C

    A 9.0 from 10 votes ends up near the mean; a 9.0 from 50,000 stays near 9.
    """
    if votes < 0:
        raise ValueError(f"votes can't be negative, got {votes}.")
    if min_votes <= 0:
        raise ValueError(f"min_votes must be positive, got {min_votes}.")
    trust = votes / (votes + min_votes)
    return trust * rating + (1 - trust) * mean


def quality_score(rating: float, votes: int, mean: float) -> float:
    """The Bayesian rating on a 0 to 1 scale, from RATING_FLOOR to RATING_CEILING."""
    bayes = bayesian_rating(rating, votes, mean)
    return _clamp((bayes - RATING_FLOOR) / (RATING_CEILING - RATING_FLOOR), 0.0, 1.0)


def popularity_score(popularity: float) -> float:
    """TMDB popularity on a 0 to 1 log scale, capped at POPULARITY_CAP."""
    if popularity <= 0:
        return 0.0
    return min(math.log1p(popularity) / math.log1p(POPULARITY_CAP), 1.0)


def mood_score(mood: Mood, genre_ids: Iterable[int]) -> float:
    """The mood fit on a -1 to 1 scale.

    A good fit is divided by MOOD_FULL_FIT: more matching genres fit better,
    up to a full match (an animated family comedy is cozier than a crime
    comedy), and past that extra genres add nothing, so quality decides.

    A bad fit counts in full, so one unwanted genre is enough to sink a movie:
    horror on a cozy night scores -1. A cozy comedy with horror in it lands at 0.
    """
    fit = mood.fit(genre_ids)
    if fit > 0:
        fit /= MOOD_FULL_FIT
    return _clamp(fit, -1.0, 1.0)


@dataclass(frozen=True)
class BaseScore:
    """The three parts of a movie's base score, kept apart for the reasons."""

    mood: float  # -1 to 1
    quality: float  # 0 to 1
    popularity: float  # 0 to 1

    @property
    def total(self) -> float:
        """Between -0.5 and 1.0."""
        return (
            MOOD_WEIGHT * self.mood
            + QUALITY_WEIGHT * self.quality
            + POPULARITY_WEIGHT * self.popularity
        )


def base_score(
    *,
    mood: Mood,
    genre_ids: Iterable[int],
    rating: float,
    votes: int,
    popularity: float,
    mean_rating: float,
) -> BaseScore:
    """Score one movie. `genre_ids` are TMDB IDs; `mean_rating` is C."""
    return BaseScore(
        mood=mood_score(mood, genre_ids),
        quality=quality_score(rating, votes, mean_rating),
        popularity=popularity_score(popularity),
    )


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(value, high))
