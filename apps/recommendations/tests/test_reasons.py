"""Unit tests for the "why this movie" reasons. No database."""

import pytest

from apps.recommendations.engine.moods import TMDBGenre as G
from apps.recommendations.engine.moods import get_mood
from apps.recommendations.engine.ranking import Candidate, RankedMovie
from apps.recommendations.engine.reasons import (
    STRONG_TASTE,
    MovieFacts,
    genres_reason,
    mood_reason,
    providers_reason,
    rating_reason,
    reasons,
    short_count,
    taste_reason,
)
from apps.recommendations.engine.scoring import BaseScore

cozy = get_mood("cozy")
NAMES: dict[int, str] = {
    G.COMEDY: "Comedy",
    G.ANIMATION: "Animation",
    G.SCIENCE_FICTION: "Science Fiction",
}
PLAIN = MovieFacts(rating=7.8, votes=9234)


def movie(
    mood: float = 0.0,
    quality: float = 0.5,
    popularity: float = 0.3,
    taste: float = 0.0,
    genres: tuple[int, ...] = (G.COMEDY,),
) -> RankedMovie:
    return RankedMovie(
        candidate=Candidate(1, genres, BaseScore(mood, quality, popularity)),
        main_genre=genres[0] if genres else None,
        taste=taste,
        jitter=0.0,
    )


def why(m: RankedMovie, facts: MovieFacts = PLAIN, **extra) -> list[str]:
    return reasons(m, mood=cozy, facts=facts, genre_names=NAMES, **extra)


# --- picking the reasons ---


def test_spec_example():
    facts = MovieFacts(rating=7.8, votes=9234, providers=("Netflix",))

    assert why(movie(mood=0.9, quality=0.7), facts) == [
        "Fits your mood: comedy",
        "7.8★ from 9k votes",
        "On Netflix",
    ]


def test_the_biggest_contribution_comes_first():
    # Quality adds 0.4 x 0.95 = 0.38; mood adds 0.5 x 0.5 = 0.25.
    assert why(movie(mood=0.5, quality=0.95)) == [
        "7.8★ from 9k votes",
        "Fits your mood: comedy",
    ]


def test_at_most_two_reasons_from_the_score():
    m = movie(mood=1.0, quality=0.9, popularity=0.95, taste=0.8)

    assert len(why(m, genre_weights={G.COMEDY: 0.8})) == 2


def test_services_make_a_third_reason():
    facts = MovieFacts(rating=8.0, votes=500, providers=("Netflix",))

    result = why(movie(mood=1.0, quality=0.8), facts)

    assert len(result) == 3
    assert result[-1] == "On Netflix"


def test_genres_fill_in_when_the_score_gives_one_reason():
    m = movie(mood=-0.5, quality=0.1, popularity=0.1, genres=(G.ANIMATION, G.COMEDY))

    assert why(m) == ["7.8★ from 9k votes", "Animation and comedy"]


def test_a_movie_with_no_named_genres_can_have_one_reason():
    assert why(movie(mood=-0.5, genres=(G.WESTERN,))) == ["7.8★ from 9k votes"]


def test_mood_isnt_claimed_when_it_doesnt_fit():
    for mood in (0.0, -1.0):
        assert not any(r.startswith("Fits") for r in why(movie(mood=mood)))


def test_mood_reason_names_what_the_mood_liked_strongest_first():
    m = movie(mood=1.0, genres=(G.ANIMATION, G.COMEDY, G.HORROR))

    assert mood_reason(m, cozy, NAMES) == "Fits your mood: comedy and animation"


def test_mood_reason_names_at_most_two_genres():
    names = {**NAMES, G.FAMILY: "Family", G.ROMANCE: "Romance"}
    m = movie(mood=1.0, genres=(G.ANIMATION, G.COMEDY, G.FAMILY, G.ROMANCE))

    assert mood_reason(m, cozy, names) == "Fits your mood: comedy and romance"


def test_mood_reason_without_genre_names():
    assert mood_reason(movie(mood=1.0), cozy, {}) == "Fits your mood"


def test_mood_reason_reads_well_for_long_labels():
    thrilling = get_mood("thrilling")
    names: dict[int, str] = {G.THRILLER: "Thriller", G.CRIME: "Crime"}
    m = movie(mood=1.0, genres=(G.CRIME, G.THRILLER))

    assert mood_reason(m, thrilling, names) == "Fits your mood: thriller and crime"


def test_genres_reason():
    assert genres_reason([G.COMEDY], NAMES) == "Comedy"
    assert (
        genres_reason([G.SCIENCE_FICTION, G.ANIMATION], NAMES)
        == "Animation and science fiction"
    )
    assert genres_reason([G.WESTERN], NAMES) is None
    assert genres_reason([], NAMES) is None


def test_popularity_only_counts_when_its_high():
    assert "Popular right now" not in why(movie(popularity=0.79))
    assert "Popular right now" in why(movie(quality=0.1, popularity=0.8))


def test_popularity_rarely_beats_mood_or_quality():
    result = why(movie(mood=0.6, quality=0.6, popularity=1.0))

    assert "Popular right now" not in result


def test_taste_can_be_the_top_reason():
    m = movie(mood=0.4, quality=0.4, taste=1.0)

    result = why(m, genre_weights={G.COMEDY: 1.0})

    assert result[0] == "Because you like comedy"


def test_strong_taste_is_shown_even_when_mood_and_rating_add_more():
    m = movie(mood=1.0, quality=0.9, taste=STRONG_TASTE)

    assert why(m, genre_weights={G.COMEDY: 0.6}) == [
        "Fits your mood: comedy",
        "Because you like comedy",
    ]


def test_weak_taste_doesnt_push_out_a_stronger_reason():
    m = movie(mood=1.0, quality=0.9, taste=STRONG_TASTE - 0.01)

    assert why(m, genre_weights={G.COMEDY: 0.6}) == [
        "Fits your mood: comedy",
        "7.8★ from 9k votes",
    ]


def test_equal_contributions_keep_a_fixed_order():
    # Quality 0.5 x 0.4 = mood 0.4 x 0.5 = 0.2: quality is listed first.
    assert why(movie(mood=0.4, quality=0.5)) == [
        "7.8★ from 9k votes",
        "Fits your mood: comedy",
    ]


def test_no_taste_profile_means_no_taste_reason():
    result = why(movie(mood=1.0, quality=0.2, taste=0.0))

    assert not any(r.startswith("Because") for r in result)


# --- taste reason ---


def test_taste_reason_names_the_users_favourite_genre_of_the_movie():
    m = movie(taste=0.5, genres=(G.COMEDY, G.ANIMATION))
    weights: dict[int, float] = {G.COMEDY: 0.3, G.ANIMATION: 0.9}

    assert taste_reason(m, weights, NAMES) == "Because you like animation"


def test_taste_reason_lowercases_long_names():
    m = movie(taste=1.0, genres=(G.SCIENCE_FICTION,))

    assert (
        taste_reason(m, {G.SCIENCE_FICTION: 1.0}, NAMES)
        == "Because you like science fiction"
    )


def test_no_taste_reason_when_taste_pulled_the_movie_down():
    m = movie(taste=-0.2, genres=(G.COMEDY, G.ANIMATION))

    assert taste_reason(m, {G.COMEDY: 0.4, G.ANIMATION: -0.8}, NAMES) is None


def test_no_taste_reason_without_a_liked_genre():
    m = movie(taste=0.5, genres=(G.COMEDY,))

    assert taste_reason(m, {G.COMEDY: -0.1}, NAMES) is None


def test_no_taste_reason_without_a_genre_name():
    m = movie(taste=0.5, genres=(G.WESTERN,))

    assert taste_reason(m, {G.WESTERN: 0.5}, NAMES) is None


def test_taste_reason_ties_go_to_the_lowest_genre_id():
    m = movie(taste=0.5, genres=(G.ANIMATION, G.COMEDY))

    assert (
        taste_reason(m, {G.COMEDY: 0.5, G.ANIMATION: 0.5}, NAMES)
        == "Because you like animation"
    )


# --- wording ---


@pytest.mark.parametrize(
    ("rating", "votes", "expected"),
    [
        (7.8, 9234, "7.8★ from 9k votes"),
        (8.0, 950, "8.0★ from 950 votes"),
        (6.25, 1, "6.2★ from 1 vote"),
        (9.0, 2_400_000, "9.0★ from 2.4M votes"),
    ],
)
def test_rating_reason(rating, votes, expected):
    assert rating_reason(rating, votes) == expected


@pytest.mark.parametrize(
    ("providers", "expected"),
    [
        (["Netflix"], "On Netflix"),
        (["Netflix", "Max"], "On Netflix and Max"),
        (["Netflix", "Max", "Disney Plus"], "On Netflix, Max and 1 more"),
        (["A", "B", "C", "D"], "On A, B and 2 more"),
    ],
)
def test_providers_reason(providers, expected):
    assert providers_reason(providers) == expected


@pytest.mark.parametrize(
    ("n", "expected"),
    [
        (0, "0"),
        (999, "999"),
        (1000, "1k"),
        (9234, "9k"),
        (31_400, "31k"),
        (999_999, "999k"),
        (1_000_000, "1M"),
        (1_250_000, "1.2M"),
        (12_000_000, "12M"),
    ],
)
def test_short_count(n, expected):
    assert short_count(n) == expected
