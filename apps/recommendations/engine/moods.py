"""Moods for the questionnaire, and how much each one likes every genre.

This is product configuration kept in code on purpose (spec §6.6): changing a
weight goes through review and tests like any other change, and the
questionnaire, the scoring and the "why this movie" reasons all read it from
here, so they can't disagree.

Weights run from -1.0 (avoid) to 1.0 (exactly this). A genre a mood doesn't
mention counts as 0. A movie's *mood fit* is the sum of the weights of its
genres (spec §8.3), so a cozy romantic comedy beats a cozy drama, and one
unwanted genre (horror on a cozy night) can sink an otherwise good match.

Genres are named by their TMDB IDs, which never change, rather than our
database IDs, which differ between databases.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import IntEnum
from types import MappingProxyType


class TMDBGenre(IntEnum):
    """TMDB's movie genres: https://developer.themoviedb.org/reference/genre-movie-list"""

    ACTION = 28
    ADVENTURE = 12
    ANIMATION = 16
    COMEDY = 35
    CRIME = 80
    DOCUMENTARY = 99
    DRAMA = 18
    FAMILY = 10751
    FANTASY = 14
    HISTORY = 36
    HORROR = 27
    MUSIC = 10402
    MYSTERY = 9648
    ROMANCE = 10749
    SCIENCE_FICTION = 878
    THRILLER = 53
    TV_MOVIE = 10770
    WAR = 10752
    WESTERN = 37


@dataclass(frozen=True)
class Mood:
    key: str  # stored in DeckRequest.mood; never rename one in use
    label: str  # shown in the questionnaire
    description: str
    weights: Mapping[TMDBGenre, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Read-only, so no code can tweak a shared mood at runtime.
        object.__setattr__(self, "weights", MappingProxyType(dict(self.weights)))

    def fit(self, genre_ids: Iterable[int]) -> float:
        """Mood fit of a movie with these TMDB genre IDs (spec §8.3).

        Plain ints work (IntEnum members equal their values), repeats count
        once, and a genre TMDB adds later simply counts as 0.
        """
        movie_genres = set(genre_ids)
        return sum(w for genre, w in self.weights.items() if genre in movie_genres)

    def liked_genres(self) -> list[TMDBGenre]:
        """Genres this mood wants, strongest first (for the reasons text)."""
        liked = [genre for genre, weight in self.weights.items() if weight > 0]
        return sorted(liked, key=lambda genre: -self.weights[genre])


G = TMDBGenre

MOODS: tuple[Mood, ...] = (
    Mood(
        "cozy",
        "Cozy",
        "Warm, easy and comforting.",
        # The example from the spec, unchanged.
        {
            G.COMEDY: 1.0,
            G.ROMANCE: 0.8,
            G.FAMILY: 0.7,
            G.ANIMATION: 0.6,
            G.HORROR: -1.0,
        },
    ),
    Mood(
        "funny",
        "Make me laugh",
        "Comedies first, nothing heavy.",
        {
            G.COMEDY: 1.0,
            G.ANIMATION: 0.5,
            G.FAMILY: 0.3,
            G.DRAMA: -0.3,
            G.DOCUMENTARY: -0.5,
            G.HORROR: -0.6,
            G.WAR: -0.8,
        },
    ),
    Mood(
        "thrilling",
        "On the edge of my seat",
        "Tension, chases and twists.",
        {
            G.THRILLER: 1.0,
            G.ACTION: 0.8,
            G.CRIME: 0.7,
            G.MYSTERY: 0.6,
            G.HORROR: 0.4,
            G.ROMANCE: -0.4,
            G.ANIMATION: -0.5,
            G.FAMILY: -0.8,
        },
    ),
    Mood(
        "mind_bending",
        "Mind-bending",
        "Puzzles, big ideas, strange worlds.",
        {
            G.SCIENCE_FICTION: 1.0,
            G.MYSTERY: 0.9,
            G.THRILLER: 0.6,
            G.FANTASY: 0.4,
            G.COMEDY: -0.2,
            G.ROMANCE: -0.3,
            G.FAMILY: -0.6,
        },
    ),
    Mood(
        "romantic",
        "Date night",
        "Love stories, sweet or funny.",
        {
            G.ROMANCE: 1.0,
            G.COMEDY: 0.6,
            G.DRAMA: 0.5,
            G.MUSIC: 0.3,
            G.DOCUMENTARY: -0.5,
            G.WAR: -0.7,
            G.HORROR: -0.8,
        },
    ),
    Mood(
        "epic",
        "Big adventure",
        "Huge worlds and high stakes.",
        {
            G.ADVENTURE: 1.0,
            G.ACTION: 0.8,
            G.FANTASY: 0.7,
            G.SCIENCE_FICTION: 0.6,
            G.HISTORY: 0.4,
            G.WAR: 0.3,
            G.DOCUMENTARY: -0.6,
            G.TV_MOVIE: -0.6,
        },
    ),
    Mood(
        "dark",
        "Dark and gritty",
        "Crime, dread and moral grey.",
        {
            G.CRIME: 1.0,
            G.THRILLER: 0.8,
            G.HORROR: 0.7,
            G.WAR: 0.5,
            G.DRAMA: 0.4,
            G.COMEDY: -0.4,
            G.ANIMATION: -0.8,
            G.FAMILY: -1.0,
        },
    ),
    Mood(
        "moving",
        "Something to feel",
        "Stories that stay with you.",
        {
            G.DRAMA: 1.0,
            G.ROMANCE: 0.5,
            G.HISTORY: 0.5,
            G.MUSIC: 0.4,
            G.WAR: 0.3,
            G.ACTION: -0.4,
            G.HORROR: -0.6,
        },
    ),
    Mood(
        "surprise",
        "Surprise me",
        "No genre preference: just good movies.",
        # No weights: every movie fits equally, so quality and taste decide.
    ),
)

MOODS_BY_KEY: Mapping[str, Mood] = MappingProxyType({mood.key: mood for mood in MOODS})

# For model and serializer fields: [("cozy", "Cozy"), ...]
MOOD_CHOICES: list[tuple[str, str]] = [(mood.key, mood.label) for mood in MOODS]


def get_mood(key: str) -> Mood:
    """The mood with this key. Raises KeyError for an unknown key."""
    return MOODS_BY_KEY[key]
