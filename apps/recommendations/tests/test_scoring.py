"""Unit tests for the base score. No database: these are pure functions."""

import math

import pytest

from apps.recommendations.engine import scoring
from apps.recommendations.engine.moods import Mood, get_mood
from apps.recommendations.engine.moods import TMDBGenre as G
from apps.recommendations.engine.scoring import (
    BaseScore,
    base_score,
    bayesian_rating,
    mood_score,
    popularity_score,
    quality_score,
)

MEAN = 6.5
cozy = get_mood("cozy")

# --- Bayesian rating ---


def test_no_votes_gives_the_mean():
    assert bayesian_rating(9.0, 0, MEAN) == MEAN


def test_votes_equal_to_m_meet_halfway():
    assert bayesian_rating(9.0, 500, MEAN) == pytest.approx((9.0 + MEAN) / 2)


def test_many_votes_keep_the_movies_own_rating():
    assert bayesian_rating(9.0, 1_000_000, MEAN) == pytest.approx(9.0, abs=0.01)


def test_spec_formula():
    v, m, r = 1200, 500, 8.1
    expected = (v / (v + m)) * r + (m / (v + m)) * MEAN

    assert bayesian_rating(r, v, MEAN) == pytest.approx(expected)


def test_a_few_perfect_votes_lose_to_many_good_ones():
    lucky = bayesian_rating(10.0, 20, MEAN)
    proven = bayesian_rating(8.0, 20_000, MEAN)

    assert lucky < proven


def test_a_low_rating_is_pulled_up_toward_the_mean():
    assert 3.0 < bayesian_rating(3.0, 100, MEAN) < MEAN


def test_more_votes_move_further_from_the_mean():
    ratings = [bayesian_rating(9.0, votes, MEAN) for votes in (10, 100, 1000, 10_000)]

    assert ratings == sorted(ratings)


def test_custom_min_votes():
    assert bayesian_rating(9.0, 100, MEAN, min_votes=100) == pytest.approx(7.75)


def test_negative_votes_are_rejected():
    with pytest.raises(ValueError, match="negative"):
        bayesian_rating(7.0, -1, MEAN)


@pytest.mark.parametrize("min_votes", [0, -5])
def test_min_votes_must_be_positive(min_votes):
    with pytest.raises(ValueError, match="positive"):
        bayesian_rating(7.0, 10, MEAN, min_votes=min_votes)


# --- quality: 0 to 1 ---


def test_quality_spreads_the_rating_from_floor_to_ceiling():
    # Bayesian rating 7.0 sits halfway between 5.5 and 8.5.
    assert quality_score(8.0, 500, 6.0) == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("rating", "expected"), [(9.0, 1.0), (9.8, 1.0), (5.0, 0.0), (2.0, 0.0)]
)
def test_quality_is_clamped_at_floor_and_ceiling(rating, expected):
    assert quality_score(rating, 10**9, MEAN) == pytest.approx(expected, abs=1e-6)


def test_a_rating_point_counts_for_a_quarter():
    gap = quality_score(8.0, 10**9, MEAN) - quality_score(7.0, 10**9, MEAN)

    assert gap == pytest.approx(1 / (scoring.RATING_CEILING - scoring.RATING_FLOOR))


# --- popularity: 0 to 1 on a log scale ---


@pytest.mark.parametrize("popularity", [0.0, -3.0])
def test_no_popularity_scores_zero(popularity):
    assert popularity_score(popularity) == 0.0


def test_the_cap_scores_one():
    assert popularity_score(scoring.POPULARITY_CAP) == pytest.approx(1.0)


def test_above_the_cap_still_scores_one():
    assert popularity_score(scoring.POPULARITY_CAP * 20) == 1.0


def test_popularity_is_logarithmic():
    expected = math.log1p(20) / math.log1p(scoring.POPULARITY_CAP)

    assert popularity_score(20) == pytest.approx(expected)


def test_log_scale_shrinks_big_gaps():
    # 10x more popular gives far less than 10x the score.
    assert popularity_score(200) < 2 * popularity_score(20)


def test_more_popular_never_scores_lower():
    values = [0.5, 1, 5, 20, 100, 400, 10_000]
    scores = [popularity_score(v) for v in values]

    assert scores == sorted(scores)


# --- mood: -1 to 1 ---


def test_one_fully_matching_genre_scores_half():
    assert mood_score(cozy, [G.COMEDY]) == pytest.approx(0.5)


def test_more_matching_genres_fit_better():
    one = mood_score(cozy, [G.COMEDY])
    two = mood_score(cozy, [G.COMEDY, G.ROMANCE])

    assert one < two == pytest.approx(0.9)


def test_a_full_match_caps_at_one():
    assert cozy.fit([G.COMEDY, G.ROMANCE, G.FAMILY]) == pytest.approx(2.5)
    assert mood_score(cozy, [G.COMEDY, G.ROMANCE, G.FAMILY]) == 1.0


def test_a_partial_match_keeps_its_weight():
    assert mood_score(cozy, [G.ANIMATION]) == pytest.approx(0.3)


def test_unrelated_genres_score_zero():
    assert mood_score(cozy, [G.WESTERN, G.DOCUMENTARY]) == 0.0


def test_no_genres_score_zero():
    assert mood_score(cozy, []) == 0.0


def test_an_unwanted_genre_cancels_a_match():
    assert mood_score(cozy, [G.COMEDY, G.HORROR]) == pytest.approx(0.0)


def test_an_animated_family_comedy_is_cozier_than_a_crime_comedy():
    family = mood_score(cozy, [G.ANIMATION, G.FAMILY, G.COMEDY])
    crime = mood_score(cozy, [G.COMEDY, G.CRIME, G.THRILLER])

    assert family > crime


def test_unwanted_genres_dont_go_below_minus_one():
    gloomy = Mood(
        "gloomy", "Gloomy", "Test only.", {G.HORROR: -1.0, G.WAR: -1.0, G.WESTERN: -1.0}
    )

    assert mood_score(gloomy, [G.HORROR, G.WAR, G.WESTERN]) == -1.0


def test_an_unwanted_genre_counts_in_full():
    assert mood_score(cozy, [G.HORROR]) == -1.0
    assert mood_score(get_mood("funny"), [G.WAR]) == pytest.approx(-0.8)


def test_surprise_mood_has_no_preference():
    assert mood_score(get_mood("surprise"), [G.HORROR, G.COMEDY]) == 0.0


# --- the base score ---


def test_total_uses_the_spec_weights():
    assert BaseScore(mood=1.0, quality=0.5, popularity=0.2).total == pytest.approx(
        0.5 * 1.0 + 0.4 * 0.5 + 0.1 * 0.2
    )


def test_weights_add_up_to_one():
    total = scoring.MOOD_WEIGHT + scoring.QUALITY_WEIGHT + scoring.POPULARITY_WEIGHT

    assert total == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("parts", "expected"),
    [((1.0, 1.0, 1.0), 1.0), ((-1.0, 0.0, 0.0), -0.5), ((0.0, 0.0, 0.0), 0.0)],
)
def test_total_range(parts, expected):
    mood, quality, popularity = parts

    assert BaseScore(mood, quality, popularity).total == pytest.approx(expected)


def score(genres, rating=7.5, votes=5000, popularity=40.0, mood=cozy):
    return base_score(
        mood=mood,
        genre_ids=genres,
        rating=rating,
        votes=votes,
        popularity=popularity,
        mean_rating=MEAN,
    )


def test_base_score_combines_the_three_parts():
    result = score([G.COMEDY, G.FAMILY], rating=8.0, votes=500, popularity=20)

    floor, ceiling = scoring.RATING_FLOOR, scoring.RATING_CEILING
    assert result.mood == pytest.approx((1.0 + 0.7) / 2)
    assert result.quality == pytest.approx(
        ((8.0 + MEAN) / 2 - floor) / (ceiling - floor)
    )
    assert result.popularity == pytest.approx(popularity_score(20))


def test_a_fitting_movie_beats_a_better_one_that_doesnt_fit():
    cozy_comedy = score([G.COMEDY], rating=7.0)
    great_war_film = score([G.WAR, G.DRAMA], rating=8.5)

    assert cozy_comedy.total > great_war_film.total


def test_among_fitting_movies_quality_decides():
    good = score([G.COMEDY], rating=8.2)
    so_so = score([G.COMEDY, G.ROMANCE, G.FAMILY], rating=6.0)

    assert good.total > so_so.total


def test_popularity_only_breaks_near_ties():
    obscure_gem = score([G.COMEDY], rating=8.0, popularity=2)
    blockbuster = score([G.COMEDY], rating=6.5, popularity=400)

    assert obscure_gem.total > blockbuster.total


def test_horror_sinks_on_a_cozy_night():
    horror = score([G.HORROR], rating=8.5, popularity=300)
    plain_drama = score([G.DRAMA], rating=6.5, popularity=10)

    assert horror.total < plain_drama.total


def test_same_movie_scores_differently_per_mood():
    genres = [G.THRILLER, G.CRIME]

    assert score(genres, mood=get_mood("thrilling")).total > score(genres).total
