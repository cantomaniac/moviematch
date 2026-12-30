"""The candidate query: filters, the SQL score, and its agreement with Python."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from django.core.cache import cache

from apps.catalog import cache as catalog_cache
from apps.catalog.models import MovieAvailability
from apps.catalog.selectors import FALLBACK_MEAN_RATING, mean_rating
from apps.catalog.tests.factories import (
    make_availability,
    make_genre,
    make_movie,
    make_provider,
)
from apps.recommendations.engine.moods import MOODS, get_mood
from apps.recommendations.engine.moods import TMDBGenre as G
from apps.recommendations.engine.scoring import base_score
from apps.recommendations.models import DeckRequest
from apps.recommendations.selectors import (
    MIN_VOTES,
    ScoredMovie,
    as_candidate,
    candidate_movies,
    facts_for,
)
from apps.recommendations.services import deck_create

pytestmark = pytest.mark.django_db


@pytest.fixture
def genres():
    """Genres with their real TMDB IDs, which the moods refer to."""
    return {
        g: make_genre(g.name.title(), tmdb_id=int(g))
        for g in (G.COMEDY, G.ROMANCE, G.FAMILY, G.HORROR, G.THRILLER, G.DRAMA)
    }


def movie(genres_by_id: dict[Any, Any], genre_list=(), **extra: Any):
    defaults: dict[str, Any] = {
        "vote_count": 1000,
        "vote_average": Decimal("7.0"),
        "popularity": 20.0,
        "runtime": 100,
        "release_date": date(2010, 6, 1),
        "original_language": "en",
    }
    m = make_movie(**{**defaults, **extra})
    m.genres.set([genres_by_id[g] for g in genre_list])
    return m


def deck(user, **answers: Any) -> DeckRequest:
    return deck_create(user, **{"mood": "cozy", **answers})


def titles(scored: list[ScoredMovie]) -> list[str]:
    return [s.movie.title for s in scored]


# --- the SQL score matches engine/scoring.py ---


@pytest.mark.parametrize("mood_key", [mood.key for mood in MOODS])
def test_sql_scores_match_the_python_reference(user, genres, mood_key):
    cases: list[tuple[tuple[G, ...], dict[str, Any]]] = [
        ((G.COMEDY,), {"vote_average": Decimal("8.4"), "vote_count": 30_000}),
        ((G.COMEDY, G.ROMANCE, G.FAMILY), {"popularity": 400.0}),
        ((G.COMEDY, G.HORROR), {"vote_count": 250}),
        ((G.HORROR, G.THRILLER), {"vote_average": Decimal("5.1")}),
        ((), {"popularity": 0.0}),
        ((G.DRAMA,), {"vote_average": Decimal("9.6"), "popularity": 0.4}),
    ]
    made = {
        movie(genres, genre_list, title=f"case {i}", **extra).pk: genre_list
        for i, (genre_list, extra) in enumerate(cases)
    }
    mood = get_mood(mood_key)
    mean = mean_rating()

    for scored in candidate_movies(deck(user, mood=mood_key)):
        m = scored.movie
        expected = base_score(
            mood=mood,
            genre_ids=made[m.pk],
            rating=float(m.vote_average),
            votes=m.vote_count,
            popularity=m.popularity,
            mean_rating=mean,
        )
        assert scored.base.mood == pytest.approx(expected.mood), m.title
        assert scored.base.quality == pytest.approx(expected.quality), m.title
        assert scored.base.popularity == pytest.approx(expected.popularity), m.title
        assert scored.base.total == pytest.approx(expected.total), m.title


def test_best_score_first(user, genres):
    movie(genres, (G.DRAMA,), title="neutral")
    movie(genres, (G.COMEDY, G.FAMILY), title="cozy")
    movie(genres, (G.HORROR,), title="horror")

    assert titles(candidate_movies(deck(user))) == ["cozy", "neutral", "horror"]


def test_ties_go_to_the_older_id(user, genres):
    first = movie(genres, (G.COMEDY,), title="first")
    second = movie(genres, (G.COMEDY,), title="second")

    assert [s.movie.pk for s in candidate_movies(deck(user))] == [first.pk, second.pk]


def test_a_movie_with_many_genres_appears_once(user, genres):
    movie(genres, (G.COMEDY, G.ROMANCE, G.FAMILY, G.DRAMA))

    assert len(candidate_movies(deck(user))) == 1


def test_no_matches_skip_the_second_step(user, django_assert_num_queries):
    d = deck(user)
    mean_rating()

    # nothing to load
    with django_assert_num_queries(1):  # the scores
        assert candidate_movies(d) == []


def test_limit(user, genres):
    for i in range(5):
        movie(genres, (G.COMEDY,), title=f"m{i}")

    assert len(candidate_movies(deck(user), limit=3)) == 3


# --- hard filters ---


def test_too_few_votes_are_left_out(user, genres):
    movie(genres, title="enough", vote_count=MIN_VOTES)
    movie(genres, title="too few", vote_count=MIN_VOTES - 1)

    assert titles(candidate_movies(deck(user))) == ["enough"]


def test_adult_movies_are_left_out(user, genres):
    movie(genres, title="adult", adult=True)

    assert candidate_movies(deck(user)) == []


def test_max_runtime(user, genres):
    movie(genres, title="short", runtime=90)
    movie(genres, title="long", runtime=121)
    movie(genres, title="unknown", runtime=None)

    assert titles(candidate_movies(deck(user, max_runtime=120))) == ["short"]
    assert len(candidate_movies(deck(user))) == 3


@pytest.mark.parametrize(
    ("era", "kept"),
    [
        ("classic", ["1979"]),
        ("retro", ["1980", "1999"]),
        ("modern", ["2000", "2015"]),
        ("recent", ["2016"]),
    ],
)
def test_era_edges(user, genres, era, kept):
    movie(genres, title="1979", release_date=date(1979, 12, 31))
    movie(genres, title="1980", release_date=date(1980, 1, 1))
    movie(genres, title="1999", release_date=date(1999, 12, 31))
    movie(genres, title="2000", release_date=date(2000, 1, 1))
    movie(genres, title="2015", release_date=date(2015, 12, 31))
    movie(genres, title="2016", release_date=date(2016, 1, 1))
    movie(genres, title="no date", release_date=None)

    assert sorted(titles(candidate_movies(deck(user, era=era)))) == kept


def test_any_era_keeps_movies_without_a_date(user, genres):
    movie(genres, title="no date", release_date=None)

    assert titles(candidate_movies(deck(user, era="any"))) == ["no date"]


def test_min_rating(user, genres):
    movie(genres, title="7.0", vote_average=Decimal("7.0"))
    movie(genres, title="6.9", vote_average=Decimal("6.9"))

    assert titles(candidate_movies(deck(user, min_rating=Decimal("7.0")))) == ["7.0"]


def test_language(user, genres):
    movie(genres, title="korean", original_language="ko")
    movie(genres, title="english", original_language="en")

    assert titles(candidate_movies(deck(user, language="ko"))) == ["korean"]
    assert len(candidate_movies(deck(user))) == 2


def test_excluded_movies_are_left_out(user, genres):
    seen = movie(genres, title="seen")
    movie(genres, title="new")

    result = candidate_movies(deck(user), exclude_movie_ids=[seen.pk])

    assert titles(result) == ["new"]


# --- only my services ---


@pytest.fixture
def netflix(user):
    provider = make_provider("Netflix")
    user.streaming_services.add(provider)
    return provider


def test_only_my_services_keeps_movies_streaming_on_them(user, genres, netflix):
    on_netflix = movie(genres, title="on netflix")
    make_availability(on_netflix, netflix)
    elsewhere = movie(genres, title="elsewhere")
    make_availability(elsewhere, make_provider("Max"))
    movie(genres, title="nowhere")

    assert titles(candidate_movies(deck(user, only_my_services=True))) == ["on netflix"]
    assert len(candidate_movies(deck(user))) == 3


def test_rent_and_buy_dont_count(user, genres, netflix):
    rental = movie(genres, title="rental")
    make_availability(rental, netflix, kind=MovieAvailability.Kind.RENT)

    assert candidate_movies(deck(user, only_my_services=True)) == []


def test_services_count_in_the_users_country_only(user, genres, netflix):
    user.country = "US"
    user.save()
    pl_only = movie(genres, title="pl only")
    make_availability(pl_only, netflix, country="PL")
    us = movie(genres, title="us")
    make_availability(us, netflix, country="US")

    assert titles(candidate_movies(deck(user, only_my_services=True))) == ["us"]


def test_no_country_means_the_default_country(user, genres, netflix, settings):
    settings.DEFAULT_COUNTRY = "PL"
    m = movie(genres, title="pl")
    make_availability(m, netflix, country="PL")

    assert titles(candidate_movies(deck(user, only_my_services=True))) == ["pl"]


def test_no_services_saved_means_no_candidates(user, genres):
    movie(genres)
    # deck_create() refuses this; the query must still cope with it.
    d = DeckRequest.objects.create(user=user, mood="cozy", only_my_services=True)

    assert candidate_movies(d) == []


# --- what each candidate carries ---


def test_user_streams_lists_only_the_users_services(user, genres, netflix):
    disney = make_provider("Disney Plus", display_priority=0)
    netflix.display_priority = 5
    netflix.save()
    user.streaming_services.add(disney)
    m = movie(genres)
    make_availability(m, netflix)
    make_availability(m, netflix, kind=MovieAvailability.Kind.ADS)
    make_availability(m, disney)
    make_availability(m, make_provider("Max"))
    make_availability(m, netflix, kind=MovieAvailability.Kind.RENT)

    [found] = candidate_movies(deck(user))

    assert facts_for(found).providers == ("Disney Plus", "Netflix")


def test_facts_for(user, genres):
    movie(genres, vote_average=Decimal("8.1"), vote_count=4321)

    [found] = candidate_movies(deck(user))

    assert facts_for(found).rating == 8.1
    assert facts_for(found).votes == 4321
    assert facts_for(found).providers == ()


def test_as_candidate_uses_tmdb_genre_ids(user, genres):
    m = movie(genres, (G.COMEDY, G.FAMILY))

    [found] = candidate_movies(deck(user))
    candidate = as_candidate(found)

    assert candidate.movie_id == m.pk
    assert sorted(candidate.genre_ids) == sorted([int(G.COMEDY), int(G.FAMILY)])
    assert candidate.base == found.base


def test_query_count(user, genres, netflix, django_assert_num_queries):
    for i in range(10):
        m = movie(genres, (G.COMEDY, G.FAMILY), title=f"m{i}")
        make_availability(m, netflix)
    d = deck(user)
    mean_rating()  # warm the cache, as it is nearly always in production

    # scores, movies, genres, streams
    with django_assert_num_queries(4):
        found = candidate_movies(d)
        for m in found:
            as_candidate(m)
            facts_for(m)


# --- the mean rating (C) ---


def test_mean_rating_averages_visible_movies_with_votes(genres):
    movie(genres, vote_average=Decimal("8.0"))
    movie(genres, vote_average=Decimal("6.0"))
    movie(genres, vote_average=Decimal("2.0"), vote_count=0)
    movie(genres, vote_average=Decimal("1.0"), adult=True)

    assert mean_rating() == pytest.approx(7.0)


def test_mean_rating_falls_back_on_an_empty_catalog():
    assert mean_rating() == FALLBACK_MEAN_RATING


def test_mean_rating_is_cached(genres, django_assert_num_queries):
    movie(genres, vote_average=Decimal("8.0"))
    mean_rating()

    with django_assert_num_queries(0):
        assert mean_rating() == pytest.approx(8.0)
    assert cache.get(catalog_cache.MEAN_RATING_KEY) == pytest.approx(8.0)


def test_a_sync_clears_the_mean_rating(genres, django_capture_on_commit_callbacks):
    movie(genres, vote_average=Decimal("8.0"))
    mean_rating()
    movie(genres, vote_average=Decimal("6.0"))

    with django_capture_on_commit_callbacks(execute=True):
        catalog_cache.forget_lists()

    assert mean_rating() == pytest.approx(7.0)
