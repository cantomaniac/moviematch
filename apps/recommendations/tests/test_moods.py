"""Mood → genre weights (spec §6.6). Pure unit tests: no database needed."""

import json
import re
from pathlib import Path

import pytest

from apps.recommendations.engine.moods import (
    MOOD_CHOICES,
    MOODS,
    MOODS_BY_KEY,
    Mood,
    TMDBGenre,
    get_mood,
)

G = TMDBGenre
WEIGHTED = [mood for mood in MOODS if mood.weights]


# Rules every mood follows


def test_keys_are_unique_short_slugs():
    keys = [mood.key for mood in MOODS]

    assert len(keys) == len(set(keys))
    # Stored in DeckRequest.mood, so they must fit a short CharField.
    assert all(re.fullmatch(r"[a-z][a-z_]{1,19}", key) for key in keys)


def test_labels_and_descriptions_are_unique_and_filled_in():
    labels = [mood.label for mood in MOODS]

    assert len(labels) == len(set(labels))
    assert all(mood.label.strip() and mood.description.strip() for mood in MOODS)


@pytest.mark.parametrize("mood", MOODS, ids=lambda mood: mood.key)
def test_weights_are_known_genres_between_minus_one_and_one(mood):
    for genre, weight in mood.weights.items():
        assert isinstance(genre, TMDBGenre)
        assert -1.0 <= weight <= 1.0
        assert weight != 0, f"{mood.key}: a 0 weight is the same as leaving it out"


@pytest.mark.parametrize("mood", WEIGHTED, ids=lambda mood: mood.key)
def test_each_mood_has_one_genre_it_wants_most(mood):
    # Same scale for every mood: the best genre is worth exactly 1.0, so no
    # mood outweighs the rating and popularity parts of the score.
    assert max(mood.weights.values()) == 1.0
    assert mood.liked_genres()  # something to name in "why this movie"


def test_there_is_a_no_preference_mood():
    surprise = get_mood("surprise")

    assert dict(surprise.weights) == {}
    assert surprise.fit([G.HORROR, G.COMEDY]) == 0


def test_cozy_is_the_example_from_the_spec():
    assert dict(get_mood("cozy").weights) == {
        G.COMEDY: 1.0,
        G.ROMANCE: 0.8,
        G.FAMILY: 0.7,
        G.ANIMATION: 0.6,
        G.HORROR: -1.0,
    }


def test_moods_cannot_be_changed_at_runtime():
    cozy = get_mood("cozy")

    with pytest.raises(TypeError):
        cozy.weights[G.HORROR] = 1.0  # type: ignore[index]
    with pytest.raises(AttributeError):
        cozy.key = "evil"  # type: ignore[misc]


def test_a_mood_keeps_a_copy_of_the_weights_it_was_given():
    weights = {G.DRAMA: 1.0}
    mood = Mood("test", "Test", "Test.", weights)

    weights[G.DRAMA] = -1.0

    assert mood.weights[G.DRAMA] == 1.0


# Lookups


def test_lookups_agree_with_the_tuple_order():
    assert list(MOODS_BY_KEY) == [mood.key for mood in MOODS]
    assert [(mood.key, mood.label) for mood in MOODS] == MOOD_CHOICES
    assert get_mood("dark") is MOODS_BY_KEY["dark"]


def test_unknown_mood_raises_key_error():
    with pytest.raises(KeyError):
        get_mood("angry")


# Mood fit


def test_fit_adds_the_weights_of_the_movies_genres():
    cozy = get_mood("cozy")

    assert cozy.fit([G.COMEDY, G.ROMANCE]) == pytest.approx(1.8)
    assert cozy.fit([G.COMEDY, G.HORROR]) == pytest.approx(0.0)
    assert cozy.fit([]) == 0


def test_fit_takes_plain_tmdb_ids_and_ignores_unknown_and_repeated_ones():
    cozy = get_mood("cozy")

    assert cozy.fit([35, 35, 10749]) == pytest.approx(1.8)  # Comedy twice
    assert cozy.fit([35, 999_999]) == pytest.approx(1.0)  # a genre TMDB adds later


def test_liked_genres_strongest_first_without_unwanted_ones():
    assert get_mood("cozy").liked_genres() == [
        G.COMEDY,
        G.ROMANCE,
        G.FAMILY,
        G.ANIMATION,
    ]


# Common sense: catches a careless weight change


@pytest.mark.parametrize(
    ("mood", "better", "worse"),
    [
        ("cozy", [G.COMEDY, G.ROMANCE], [G.HORROR, G.THRILLER]),
        ("funny", [G.COMEDY], [G.WAR, G.DRAMA]),
        ("thrilling", [G.THRILLER, G.CRIME], [G.FAMILY, G.ANIMATION]),
        ("mind_bending", [G.SCIENCE_FICTION, G.MYSTERY], [G.FAMILY, G.COMEDY]),
        ("romantic", [G.ROMANCE, G.COMEDY], [G.HORROR]),
        ("epic", [G.ADVENTURE, G.FANTASY], [G.DOCUMENTARY]),
        ("dark", [G.CRIME, G.THRILLER], [G.FAMILY, G.ANIMATION]),
        ("moving", [G.DRAMA, G.HISTORY], [G.ACTION, G.HORROR]),
    ],
)
def test_obvious_matches_beat_obvious_mismatches(mood, better, worse):
    mood = get_mood(mood)

    assert mood.fit(better) > 0 > mood.fit(worse)


def test_every_weighted_mood_is_checked_above():
    checked = {"cozy", "funny", "thrilling", "mind_bending", "romantic", "epic"}
    checked |= {"dark", "moving"}

    assert {mood.key for mood in WEIGHTED} == checked


# TMDB genre IDs


def test_genre_ids_match_tmdb():
    """Our sample TMDB response (tests/fixtures) agrees with the enum."""
    fixture = Path(__file__).parents[2] / "catalog/tests/fixtures/tmdb/genres.json"

    for genre in json.loads(fixture.read_text(encoding="utf-8"))["genres"]:
        assert TMDBGenre(genre["id"]).name == genre["name"].upper().replace(" ", "_")


def test_all_19_tmdb_movie_genres_are_listed():
    assert len(TMDBGenre) == 19
