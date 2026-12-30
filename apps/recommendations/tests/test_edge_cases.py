"""Edge cases for the whole engine: odd catalogs, extreme values, and the full
path from a saved DeckRequest to finished cards.

The per-module tests cover each function; these check that the pieces still
hold together when the data is unusual.
"""

import uuid
from collections import Counter
from datetime import date
from decimal import Decimal
from itertools import pairwise
from typing import Any

import pytest

from apps.catalog.models import Genre, MovieAvailability
from apps.catalog.selectors import mean_rating
from apps.catalog.tests.factories import (
    make_availability,
    make_genre,
    make_movie,
    make_provider,
)
from apps.recommendations.engine import ranking, scoring
from apps.recommendations.engine.moods import MOODS, get_mood
from apps.recommendations.engine.moods import TMDBGenre as G
from apps.recommendations.engine.ranking import Candidate, RankedMovie, rerank
from apps.recommendations.engine.reasons import reasons
from apps.recommendations.engine.scoring import BaseScore, base_score, bayesian_rating
from apps.recommendations.models import DeckRequest
from apps.recommendations.selectors import as_candidate, candidate_movies, facts_for
from apps.recommendations.services import deck_create

UNKNOWN_GENRE = 99_999  # a genre TMDB might add later; no mood mentions it
BIGGEST_VOTE_COUNT = 2_147_483_647  # PositiveIntegerField's ceiling


# --- pure engine, no database ---


def test_bayesian_rating_survives_the_largest_vote_count():
    assert bayesian_rating(8.0, BIGGEST_VOTE_COUNT, 6.5) == pytest.approx(8.0)


@pytest.mark.parametrize(("mean", "expected"), [(9.5, 1.0), (3.0, 0.0)])
def test_a_movie_with_no_votes_takes_the_catalogs_mean(mean, expected):
    # A tiny catalog can have a mean outside the quality range; it's clamped.
    assert scoring.quality_score(4.0, 0, mean) == expected


def test_unknown_genres_are_neutral_everywhere():
    cozy = get_mood("cozy")
    candidate = Candidate(1, (UNKNOWN_GENRE,), BaseScore(0.0, 0.5, 0.5))

    [only] = rerank([candidate], deck_id=uuid.uuid4(), genre_weights={G.COMEDY: 1.0})

    assert scoring.mood_score(cozy, [UNKNOWN_GENRE]) == 0.0
    assert only.main_genre == UNKNOWN_GENRE
    assert only.taste == 0.0


def test_a_zero_size_deck_is_empty():
    pool = [Candidate(i, (G.COMEDY,), BaseScore(0.5, 0.5, 0.5)) for i in range(5)]

    assert rerank(pool, deck_id=uuid.uuid4(), size=0) == []


def test_identical_candidates_still_give_a_full_repeatable_deck():
    pool = [Candidate(i, (G.COMEDY,), BaseScore(0.5, 0.5, 0.5)) for i in range(100)]
    deck_id = uuid.uuid4()

    first = rerank(pool, deck_id=deck_id)
    again = rerank(pool, deck_id=deck_id)

    assert len(first) == ranking.DECK_SIZE
    assert [m.movie_id for m in first] == [m.movie_id for m in again]


def test_taste_moves_a_movie_by_at_most_its_weight():
    candidate = Candidate(1, (G.HORROR,), BaseScore(0.5, 0.5, 0.5))
    deck_id = uuid.uuid4()

    [loved] = rerank([candidate], deck_id=deck_id, genre_weights={G.HORROR: 1.0})
    [hated] = rerank([candidate], deck_id=deck_id, genre_weights={G.HORROR: -1.0})

    assert loved.final - hated.final == pytest.approx(2 * ranking.TASTE_WEIGHT)


def test_the_nudge_never_swaps_movies_further_apart_than_twice_its_size():
    gap = 2 * ranking.JITTER + 0.001
    pool = [
        Candidate(
            i, ((G.COMEDY,), (G.DRAMA,), (G.FAMILY,))[i % 3], base_of(1 - i * gap)
        )
        for i in range(12)
    ]

    for _ in range(100):
        deck = rerank(pool, deck_id=uuid.uuid4(), size=12)
        assert [m.movie_id for m in deck] == list(range(12))


def base_of(total: float) -> BaseScore:
    return BaseScore(mood=total * 2, quality=0.0, popularity=0.0)


# --- through the database ---


@pytest.fixture
def genres():
    by_id: dict[int, Genre] = {
        int(g): make_genre(g.name.title(), tmdb_id=int(g)) for g in G
    }
    by_id[UNKNOWN_GENRE] = make_genre("Something New", tmdb_id=UNKNOWN_GENRE)
    return by_id


def movie(genres: dict[Any, Any], genre_list=(G.COMEDY,), **extra: Any):
    defaults: dict[str, Any] = {
        "vote_count": 1000,
        "vote_average": Decimal("7.0"),
        "popularity": 20.0,
        "runtime": 100,
        "release_date": date(2010, 6, 1),
    }
    m = make_movie(**{**defaults, **extra})
    m.genres.set([genres[g] for g in genre_list])
    return m


def build_deck(
    d: DeckRequest, genre_weights=None
) -> list[tuple[RankedMovie, list[str]]]:
    """The same steps as the deck service: query, re-rank, explain."""
    found = {s.movie.pk: s for s in candidate_movies(d)}
    deck = rerank(
        [as_candidate(s) for s in found.values()],
        deck_id=d.pk,
        genre_weights=genre_weights,
    )
    names = {g.tmdb_id: g.name for s in found.values() for g in s.movie.genres.all()}
    mood = get_mood(d.mood)
    return [
        (
            card,
            reasons(
                card,
                mood=mood,
                facts=facts_for(found[card.movie_id]),
                genre_weights=genre_weights,
                genre_names=names,
            ),
        )
        for card in deck
    ]


pytestmark_db = pytest.mark.django_db


@pytestmark_db
def test_an_empty_catalog_gives_an_empty_deck(user):
    assert build_deck(DeckRequest.objects.create(user=user, mood="cozy")) == []


@pytestmark_db
def test_a_one_movie_catalog_gives_a_one_card_deck(user, genres):
    movie(genres, (G.COMEDY, G.FAMILY), title="Only One")

    [(card, why)] = build_deck(DeckRequest.objects.create(user=user, mood="cozy"))

    assert 2 <= len(why) <= 3
    assert card.candidate.base.mood == pytest.approx((1.0 + 0.7) / 2)


@pytestmark_db
@pytest.mark.parametrize("mood_key", [mood.key for mood in MOODS])
def test_sql_and_python_agree_at_the_extremes(user, genres, mood_key):
    extremes: list[dict[str, Any]] = [
        {"vote_count": BIGGEST_VOTE_COUNT, "vote_average": Decimal("10.0")},
        {"vote_count": 200, "vote_average": Decimal("0.0")},
        {"popularity": 1_000_000.0},
        {"popularity": 0.0},
        {"popularity": 0.001},
    ]
    genre_sets = [(UNKNOWN_GENRE,), (G.HORROR, G.WAR, G.DOCUMENTARY), tuple(G)]
    for i, extra in enumerate(extremes):
        movie(genres, genre_sets[i % len(genre_sets)], title=f"extreme {i}", **extra)
    mood = get_mood(mood_key)
    mean = mean_rating()

    for scored in candidate_movies(
        DeckRequest.objects.create(user=user, mood=mood_key)
    ):
        m = scored.movie
        expected = base_score(
            mood=mood,
            genre_ids=[g.tmdb_id for g in m.genres.all()],
            rating=float(m.vote_average),
            votes=m.vote_count,
            popularity=m.popularity,
            mean_rating=mean,
        )
        assert scored.base.total == pytest.approx(expected.total), m.title


@pytestmark_db
def test_duplicate_streams_dont_duplicate_a_movie(user, genres):
    netflix, disney = make_provider("Netflix"), make_provider("Disney Plus")
    user.streaming_services.add(netflix, disney)
    m = movie(genres)
    make_availability(m, netflix)
    make_availability(m, netflix, kind=MovieAvailability.Kind.ADS)
    make_availability(m, disney)
    make_availability(m, disney, kind=MovieAvailability.Kind.FREE)

    found = candidate_movies(deck_create(user, mood="cozy", only_my_services=True))

    assert len(found) == 1
    assert sorted(facts_for(found[0]).providers) == ["Disney Plus", "Netflix"]


@pytestmark_db
@pytest.mark.parametrize(
    "answers",
    [
        {"max_runtime": 1},
        {"era": "classic"},
        {"min_rating": Decimal("9.9")},
        {"language": "xx"},
    ],
)
def test_answers_nothing_matches_give_an_empty_deck(user, genres, answers):
    movie(genres)

    assert (
        build_deck(DeckRequest.objects.create(user=user, mood="cozy", **answers)) == []
    )


@pytestmark_db
def test_excluding_every_match_gives_an_empty_deck(user, genres):
    ids = [movie(genres, title=f"m{i}").pk for i in range(3)]

    d = DeckRequest.objects.create(user=user, mood="cozy")

    assert candidate_movies(d, exclude_movie_ids=ids) == []


@pytestmark_db
def test_a_one_genre_catalog_still_fills_the_deck(user, genres):
    for i in range(40):
        movie(genres, (G.COMEDY,), title=f"comedy {i}")

    deck = build_deck(DeckRequest.objects.create(user=user, mood="funny"))

    assert len(deck) == ranking.DECK_SIZE
    assert len({card.movie_id for card, _ in deck}) == ranking.DECK_SIZE


@pytestmark_db
def test_the_full_path_on_a_varied_catalog(user, genres):
    mixes = [
        (G.COMEDY, G.FAMILY),
        (G.COMEDY, G.ROMANCE),
        (G.ANIMATION, G.FAMILY, G.ADVENTURE),
        (G.COMEDY, G.DRAMA),
        (G.ROMANCE, G.DRAMA),
        (G.FANTASY, G.FAMILY),
        (G.HORROR,),
        (G.THRILLER, G.CRIME),
    ]
    for i in range(160):
        movie(
            genres,
            mixes[i % len(mixes)],
            title=f"movie {i}",
            vote_average=Decimal(f"{5 + (i * 7) % 40 / 10:.1f}"),
            vote_count=200 + (i * 997) % 20_000,
            popularity=1 + (i * 13) % 90,
        )
    d = DeckRequest.objects.create(user=user, mood="cozy")

    deck = build_deck(d)
    again = build_deck(d)
    mains = [card.main_genre for card, _ in deck]

    assert len(deck) == ranking.DECK_SIZE
    assert len({card.movie_id for card, _ in deck}) == ranking.DECK_SIZE
    assert [card.movie_id for card, _ in deck] == [card.movie_id for card, _ in again]
    assert max(Counter(mains).values()) <= int(
        ranking.MAX_GENRE_SHARE * ranking.DECK_SIZE
    )
    assert all(
        not (a == b == c) for a, b, c in zip(mains, mains[1:], mains[2:], strict=False)
    )
    assert all(2 <= len(why) <= 3 for _, why in deck)
    assert not any(G.HORROR in card.candidate.genre_ids for card, _ in deck)
    finals = [card.final for card, _ in deck]
    assert (
        sum(b > a for a, b in pairwise(finals)) < len(finals) / 2
    )  # mostly best first


@pytestmark_db
def test_taste_shifts_a_real_deck(user, genres):
    for i in range(120):
        movie(
            genres,
            ((G.COMEDY, G.FAMILY), (G.ANIMATION, G.FAMILY), (G.COMEDY, G.ROMANCE))[
                i % 3
            ],
            title=f"movie {i}",
            vote_average=Decimal(f"{6 + (i * 3) % 25 / 10:.1f}"),
        )
    d = DeckRequest.objects.create(user=user, mood="cozy")

    def animated(cards):
        return sum(G.ANIMATION in card.candidate.genre_ids for card, _ in cards)

    plain = build_deck(d)
    liked = build_deck(d, genre_weights={G.ANIMATION: 1.0})

    assert animated(liked) > animated(plain)
