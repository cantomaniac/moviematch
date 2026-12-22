"""Re-ranking: from ~300 scored candidates to the deck of 30 (spec §8.3).

The candidate query has already filtered the catalog and given every movie its
base score. Here, in plain Python:

1. Taste: final = base + 0.3 · taste affinity (from the user's past swipes).
2. Variety: a small random nudge, seeded from the deck ID, so near-ties come
   out in a different order in each deck, but the same deck always comes out
   the same (tests and "show me that deck again" rely on it).
3. Diversity: no more than 2 movies in a row with the same main genre, and no
   main genre in more than 40% of the deck. A movie's main genre is its least
   common genre among the candidates: what sets it apart from the rest.

Pure functions with no database access: the selector passes the data in.
"""

import random
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from apps.recommendations.engine.scoring import BaseScore

DECK_SIZE = 30

# How much the user's taste can move a movie, on top of the base score
# (which runs from -0.5 to 1.0).
TASTE_WEIGHT = 0.3

# The random nudge is up to this much either way. Top candidates often sit
# within a few hundredths of each other, so this reshuffles near-ties without
# letting a weak movie jump a clearly better one.
JITTER = 0.03

MAX_IN_A_ROW = 2  # movies in a row with the same main genre
MAX_GENRE_SHARE = 0.4  # of the deck, for any one main genre


@dataclass(frozen=True)
class Candidate:
    """One movie from the candidate query. Genre IDs are TMDB's."""

    movie_id: int
    genre_ids: tuple[int, ...]
    base: BaseScore


@dataclass(frozen=True)
class RankedMovie:
    """A candidate with everything that decided its place in the deck."""

    candidate: Candidate
    main_genre: int | None
    taste: float  # the taste affinity, -1 to 1
    jitter: float
    final: float = field(init=False)

    def __post_init__(self) -> None:
        final = self.candidate.base.total + TASTE_WEIGHT * self.taste + self.jitter
        object.__setattr__(self, "final", final)

    @property
    def movie_id(self) -> int:
        return self.candidate.movie_id


def taste_affinity(
    genre_weights: Mapping[int, float], genre_ids: Iterable[int]
) -> float:
    """The average of the user's weights over the movie's genres.

    `genre_weights` maps TMDB genre IDs to -1..1 (the TasteProfile).
    A genre the user has no weight for counts as 0, and a movie with no
    genres, or a user with no profile yet, gets 0: no boost, no penalty.
    """
    genres = set(genre_ids)
    if not genres:
        return 0.0
    return sum(genre_weights.get(genre, 0.0) for genre in genres) / len(genres)


def genre_counts(candidates: Iterable[Candidate]) -> Counter[int]:
    """How many candidates have each genre."""
    return Counter(genre for c in candidates for genre in set(c.genre_ids))


def main_genre(genre_ids: Iterable[int], counts: Mapping[int, int]) -> int | None:
    """The genre a movie counts as for the diversity rules.

    It's the movie's least common genre among the candidates, the one that
    sets it apart. Most movies in a "thrilling" deck are thrillers, so
    counting them all as thrillers would leave the rules nothing to do;
    this way a crime thriller counts as crime and a sci-fi thriller as
    sci-fi. Ties go to the lowest TMDB ID, so the answer never depends on
    the order genres arrive in.
    """
    genres = set(genre_ids)
    if not genres:
        return None
    return min(genres, key=lambda genre: (counts.get(genre, 0), genre))


def jitter(deck_id: uuid.UUID, movie_id: int) -> float:
    """The random nudge for one movie in one deck, from -JITTER to JITTER.

    Seeded from both IDs, so it doesn't depend on the order of the
    candidates, and a movie gets a different nudge in every deck.
    """
    return random.Random(f"{deck_id}:{movie_id}").uniform(-JITTER, JITTER)  # noqa: S311  # not for security


def rerank(
    candidates: Iterable[Candidate],
    *,
    deck_id: uuid.UUID,
    genre_weights: Mapping[int, float] | None = None,
    size: int = DECK_SIZE,
) -> list[RankedMovie]:
    """Pick and order the deck: taste, then the seeded nudge, then diversity."""
    pool = list(candidates)
    counts = genre_counts(pool)
    weights = genre_weights or {}
    ranked = [
        RankedMovie(
            candidate=candidate,
            main_genre=main_genre(candidate.genre_ids, counts),
            taste=taste_affinity(weights, candidate.genre_ids),
            jitter=jitter(deck_id, candidate.movie_id),
        )
        for candidate in pool
    ]
    # Best first; the movie ID settles exact ties so the order is stable.
    ranked.sort(key=lambda movie: (-movie.final, movie.movie_id))
    return diversify(ranked, size=size)


def diversify(ranked: Sequence[RankedMovie], *, size: int) -> list[RankedMovie]:
    """Take the best movies that keep the deck varied. `ranked` is best first.

    Each slot goes to the best remaining movie that breaks neither rule:
    no more than MAX_IN_A_ROW in a row with one main genre, and no main genre
    over MAX_GENRE_SHARE of the deck. If no remaining movie fits (a candidate
    pool with too little variety), the best remaining one takes the slot
    anyway: a full deck matters more than perfect variety.

    Movies with no genres have no main genre and are never held back.
    """
    cap = max(1, int(MAX_GENRE_SHARE * size))
    remaining = list(ranked)
    deck: list[RankedMovie] = []
    per_genre: Counter[int] = Counter()

    def fits(movie: RankedMovie) -> bool:
        genre = movie.main_genre
        if genre is None:
            return True
        if per_genre[genre] >= cap:
            return False
        recent = deck[-MAX_IN_A_ROW:]
        return not (
            len(recent) == MAX_IN_A_ROW
            and all(previous.main_genre == genre for previous in recent)
        )

    while remaining and len(deck) < size:
        index = next((i for i, movie in enumerate(remaining) if fits(movie)), 0)
        movie = remaining.pop(index)
        deck.append(movie)
        if movie.main_genre is not None:
            per_genre[movie.main_genre] += 1
    return deck
