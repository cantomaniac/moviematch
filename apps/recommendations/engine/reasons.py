"""Why this movie? Two or three short reasons on each card (spec §8.3, step 5).

The reasons come from whichever parts of the score did the most for the
movie, so they explain the real ranking rather than decorate it:

    mood        "Fits your mood: comedy and family"
    quality     "8.5★ from 31k votes"
    taste       "Because you like science fiction"
    popularity  "Popular right now"

If that gives fewer than two, the movie's genres fill in ("Crime and drama").
When the movie streams on one of the user's services, "On Netflix" comes last.
Pure functions: the selector passes in the facts the engine doesn't keep.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from apps.recommendations.engine import scoring
from apps.recommendations.engine.moods import Mood
from apps.recommendations.engine.ranking import TASTE_WEIGHT, RankedMovie

MAX_SCORE_REASONS = 2  # from the score; "On <service>" can make it 3
MAX_PROVIDERS_NAMED = 2

# From this affinity on, taste always gets one of the score's places. By size
# alone it almost never would: mood and rating can each add more than the 0.3
# that taste adds at most, and then nobody sees their swipes at work.
STRONG_TASTE = 0.4

# A popularity part this high (TMDB popularity of about 40, the top few
# percent of the catalog) is worth saying out loud.
POPULAR_FROM = 0.8


@dataclass(frozen=True)
class MovieFacts:
    """What the reasons quote that the score doesn't keep."""

    rating: float  # TMDB, out of 10
    votes: int
    # The user's services the movie streams on, in display order.
    providers: tuple[str, ...] = ()


def reasons(
    movie: RankedMovie,
    *,
    mood: Mood,
    facts: MovieFacts,
    genre_weights: Mapping[int, float] | None = None,
    genre_names: Mapping[int, str] | None = None,
) -> list[str]:
    """The reasons for one card, strongest first.

    Each part of the score that helped is a possible reason, weighed by how
    much it added to the final score. The quality line is always possible,
    since it's a plain fact. The best MAX_SCORE_REASONS make it, and strong
    taste takes the last place if it isn't among them. With only one reason,
    the movie's genres are added. "On <service>" comes last.
    """
    names = genre_names or {}
    base = movie.candidate.base
    found: list[tuple[float, str]] = [
        (
            scoring.QUALITY_WEIGHT * base.quality,
            rating_reason(facts.rating, facts.votes),
        )
    ]
    if base.mood > 0:
        found.append((scoring.MOOD_WEIGHT * base.mood, mood_reason(movie, mood, names)))
    taste = taste_reason(movie, genre_weights or {}, names)
    if taste:
        found.append((TASTE_WEIGHT * movie.taste, taste))
    if base.popularity >= POPULAR_FROM:
        found.append((scoring.POPULARITY_WEIGHT * base.popularity, "Popular right now"))

    # Strongest first; on a tie, the order above (Python's sort is stable).
    found.sort(key=lambda item: -item[0])
    chosen = [text for _, text in found[:MAX_SCORE_REASONS]]
    if taste and movie.taste >= STRONG_TASTE and taste not in chosen:
        chosen[-1] = taste
    if len(chosen) < MAX_SCORE_REASONS:
        genres = genres_reason(movie.candidate.genre_ids, names)
        if genres:
            chosen.append(genres)
    if facts.providers:
        chosen.append(providers_reason(facts.providers))
    return chosen


def mood_reason(movie: RankedMovie, mood: Mood, genre_names: Mapping[int, str]) -> str:
    """'Fits your mood: comedy and family': the genres the mood liked.

    Mood labels are phrases ("On the edge of my seat"), so naming the
    matching genres reads better than quoting the label, and says more.
    """
    weights = {int(genre): weight for genre, weight in mood.weights.items()}
    liked = sorted(
        (g for g in set(movie.candidate.genre_ids) if weights.get(g, 0.0) > 0),
        key=lambda g: (-weights[g], g),
    )
    named = [genre_names[g].lower() for g in liked if g in genre_names]
    if not named:
        return "Fits your mood"
    return f"Fits your mood: {join_names(named[:2])}"


def genres_reason(
    genre_ids: Sequence[int], genre_names: Mapping[int, str]
) -> str | None:
    """'Crime and drama': the movie's first two named genres."""
    named = [genre_names[g] for g in sorted(set(genre_ids)) if g in genre_names]
    if not named:
        return None
    first, *rest = named[:2]
    return join_names([first, *(name.lower() for name in rest)])


def join_names(names: Sequence[str]) -> str:
    """['a'] -> 'a', ['a', 'b'] -> 'a and b'."""
    return " and ".join(names)


def rating_reason(rating: float, votes: int) -> str:
    """'7.8★ from 9k votes'."""
    return (
        f"{rating:.1f}★ from {short_count(votes)} {'vote' if votes == 1 else 'votes'}"
    )


def taste_reason(
    movie: RankedMovie,
    genre_weights: Mapping[int, float],
    genre_names: Mapping[int, str],
) -> str | None:
    """'Because you like comedy': the movie's genre the user likes most.

    None when the user's taste didn't lift this movie, or when we have no
    name for the genre.
    """
    if movie.taste <= 0:
        return None
    liked = [g for g in movie.candidate.genre_ids if genre_weights.get(g, 0.0) > 0]
    if not liked:
        return None
    favourite = max(liked, key=lambda g: (genre_weights[g], -g))
    name = genre_names.get(favourite)
    return f"Because you like {name.lower()}" if name else None


def providers_reason(providers: Sequence[str]) -> str:
    """'On Netflix', 'On Netflix and Max', 'On Netflix, Max and 1 more'."""
    named = list(providers[:MAX_PROVIDERS_NAMED])
    rest = len(providers) - len(named)
    if rest:
        return f"On {', '.join(named)} and {rest} more"
    return f"On {' and '.join(named)}"


def short_count(n: int) -> str:
    """950 -> '950', 9_234 -> '9k', 31_400 -> '31k', 1_250_000 -> '1.2M'."""
    if n < 1000:
        return str(n)
    if n < 1_000_000:
        return f"{n // 1000}k"
    millions = n / 1_000_000
    return f"{millions:.1f}".rstrip("0").rstrip(".") + "M"
