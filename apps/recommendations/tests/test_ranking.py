"""Unit tests for re-ranking. No database: these are pure functions."""

import uuid
from collections import Counter

import pytest

from apps.recommendations.engine import ranking
from apps.recommendations.engine.moods import TMDBGenre as G
from apps.recommendations.engine.ranking import (
    Candidate,
    RankedMovie,
    diversify,
    genre_counts,
    jitter,
    main_genre,
    rerank,
    taste_affinity,
)
from apps.recommendations.engine.scoring import BaseScore

DECK = uuid.UUID("0193a3f2-6c1e-7b4a-9d2e-5f8c1a2b3c4d")
OTHER_DECK = uuid.UUID("11111111-2222-4333-8444-555555555555")


def base(total: float) -> BaseScore:
    """A base score with exactly this total (mood weight is 0.5)."""
    return BaseScore(mood=total * 2, quality=0.0, popularity=0.0)


def candidate(movie_id: int, genres=(G.COMEDY,), total: float = 0.5) -> Candidate:
    return Candidate(movie_id=movie_id, genre_ids=tuple(genres), base=base(total))


def ranked(movie_id: int, genre: int | None, final: float) -> RankedMovie:
    genres = () if genre is None else (genre,)
    return RankedMovie(
        candidate=candidate(movie_id, genres, final),
        main_genre=genre,
        taste=0.0,
        jitter=0.0,
    )


@pytest.fixture
def no_jitter(monkeypatch):
    monkeypatch.setattr(ranking, "JITTER", 0.0)


def ids(deck):
    return [movie.movie_id for movie in deck]


# --- taste affinity ---


def test_no_profile_means_no_taste():
    assert taste_affinity({}, [G.COMEDY, G.DRAMA]) == 0.0


def test_no_genres_means_no_taste():
    assert taste_affinity({G.COMEDY: 1.0}, []) == 0.0


def test_taste_is_the_average_over_the_movies_genres():
    weights: dict[int, float] = {G.COMEDY: 0.8, G.DRAMA: -0.2}

    assert taste_affinity(weights, [G.COMEDY, G.DRAMA]) == pytest.approx(0.3)


def test_unknown_genres_count_as_zero_in_the_average():
    assert taste_affinity(
        {G.COMEDY: 0.9}, [G.COMEDY, G.WESTERN, G.WAR]
    ) == pytest.approx(0.3)


def test_repeated_genres_count_once():
    assert taste_affinity({G.COMEDY: 0.6}, [G.COMEDY, G.COMEDY]) == pytest.approx(0.6)


def test_disliked_genres_give_negative_taste():
    assert taste_affinity({G.HORROR: -1.0}, [G.HORROR]) == -1.0


# --- main genre ---


def test_genre_counts_count_each_movie_once_per_genre():
    pool = [candidate(1, (G.COMEDY, G.DRAMA)), candidate(2, (G.COMEDY, G.COMEDY))]

    assert genre_counts(pool) == {G.COMEDY: 2, G.DRAMA: 1}


def test_main_genre_is_the_least_common_among_candidates():
    counts: dict[int, int] = {G.THRILLER: 286, G.CRIME: 40, G.SCIENCE_FICTION: 12}

    assert main_genre([G.THRILLER, G.CRIME], counts) == G.CRIME
    assert (
        main_genre([G.THRILLER, G.CRIME, G.SCIENCE_FICTION], counts)
        == G.SCIENCE_FICTION
    )
    assert main_genre([G.THRILLER], counts) == G.THRILLER


def test_main_genre_ties_go_to_the_lowest_id():
    counts: dict[int, int] = {G.WAR: 5, G.DRAMA: 5, G.CRIME: 5}

    assert main_genre([G.WAR, G.DRAMA, G.CRIME], counts) == min(G.WAR, G.DRAMA, G.CRIME)


def test_main_genre_ignores_order():
    genres = [G.THRILLER, G.CRIME, G.DRAMA]
    counts: dict[int, int] = {G.THRILLER: 9, G.CRIME: 4, G.DRAMA: 4}

    assert main_genre(genres, counts) == main_genre(reversed(genres), counts)


def test_a_movie_with_no_genres_has_no_main_genre():
    assert main_genre([], {G.COMEDY: 3}) is None


@pytest.mark.usefixtures("no_jitter")
def test_a_deck_of_one_genre_is_varied_by_its_second_genres():
    # Every candidate is a thriller, as in a real "thrilling" pool.
    seconds = [G.CRIME, G.ACTION, G.SCIENCE_FICTION, G.MYSTERY, G.HORROR]
    pool = [
        candidate(i, (G.THRILLER, seconds[i % 5]), total=1 - i / 1000)
        for i in range(300)
    ]

    deck = rerank(pool, deck_id=DECK)
    mains = Counter(movie.main_genre for movie in deck)

    assert G.THRILLER not in mains
    assert max(mains.values()) <= 12


# --- jitter ---


def test_jitter_stays_within_bounds():
    nudges = [jitter(uuid.uuid4(), movie_id) for movie_id in range(500)]

    assert all(-ranking.JITTER <= nudge <= ranking.JITTER for nudge in nudges)
    assert min(nudges) < 0 < max(nudges)


def test_jitter_is_the_same_for_the_same_deck_and_movie():
    assert jitter(DECK, 42) == jitter(DECK, 42)


def test_jitter_differs_between_decks():
    assert jitter(DECK, 42) != jitter(OTHER_DECK, 42)


def test_jitter_differs_between_movies():
    assert jitter(DECK, 42) != jitter(DECK, 43)


# --- final score ---


def test_final_adds_taste_and_jitter_to_the_base():
    movie = RankedMovie(
        candidate=candidate(1, total=0.6), main_genre=G.COMEDY, taste=0.5, jitter=0.01
    )

    assert movie.final == pytest.approx(0.6 + 0.3 * 0.5 + 0.01)
    assert movie.movie_id == 1


def test_ranked_movies_are_read_only():
    movie = ranked(1, G.COMEDY, 0.5)

    with pytest.raises(AttributeError):
        movie.final = 1.0  # type: ignore[misc]


# --- rerank ---


@pytest.mark.usefixtures("no_jitter")
def test_best_base_score_comes_first():
    genres = [(G.COMEDY,), (G.ROMANCE,), (G.FAMILY,)]
    pool = [candidate(i, genres[i % 3], total=i / 100) for i in range(1, 10)]

    assert ids(rerank(pool, deck_id=DECK)) == list(range(9, 0, -1))


@pytest.mark.usefixtures("no_jitter")
def test_exact_ties_are_settled_by_movie_id():
    pool = [
        candidate(3, (G.COMEDY,)),
        candidate(1, (G.ROMANCE,)),
        candidate(2, (G.FAMILY,)),
    ]

    assert ids(rerank(pool, deck_id=DECK)) == [1, 2, 3]


@pytest.mark.usefixtures("no_jitter")
def test_taste_can_lift_a_movie_past_a_better_scored_one():
    pool = [
        candidate(1, (G.COMEDY,), total=0.60),
        candidate(2, (G.ANIMATION,), total=0.55),
    ]

    plain = rerank(pool, deck_id=DECK)
    with_taste = rerank(pool, deck_id=DECK, genre_weights={G.ANIMATION: 0.5})

    assert ids(plain) == [1, 2]
    assert ids(with_taste) == [2, 1]
    assert with_taste[0].taste == 0.5


def test_jitter_reorders_near_ties_between_decks():
    genres = [(G.COMEDY,), (G.ROMANCE,), (G.FAMILY,), (G.ANIMATION,)]
    pool = [candidate(i, genres[i % 4], total=0.5) for i in range(40)]

    orders = {tuple(ids(rerank(pool, deck_id=uuid.uuid4(), size=10))) for _ in range(5)}

    assert len(orders) > 1


def test_jitter_cant_beat_a_clear_gap():
    pool = [candidate(1, (G.COMEDY,), total=0.8), candidate(2, (G.ROMANCE,), total=0.7)]

    for _ in range(50):
        assert ids(rerank(pool, deck_id=uuid.uuid4())) == [1, 2]


def test_the_same_deck_always_comes_out_the_same():
    genres = [(G.COMEDY,), (G.ROMANCE,), (G.FAMILY,), (G.ANIMATION,), (G.DRAMA,)]
    pool = [candidate(i, genres[i % 5], total=0.5 + (i % 7) / 100) for i in range(100)]

    first = rerank(pool, deck_id=DECK)
    again = rerank(list(reversed(pool)), deck_id=DECK)

    assert ids(first) == ids(again)


def test_deck_is_cut_to_size():
    pool = [
        candidate(i, ((G.COMEDY,), (G.ROMANCE,), (G.FAMILY,))[i % 3])
        for i in range(300)
    ]

    assert len(rerank(pool, deck_id=DECK)) == ranking.DECK_SIZE
    assert len(rerank(pool, deck_id=DECK, size=50)) == 50


def test_a_small_pool_gives_a_small_deck():
    pool = [candidate(i) for i in range(5)]

    assert len(rerank(pool, deck_id=DECK)) == 5


def test_no_candidates_give_an_empty_deck():
    assert rerank([], deck_id=DECK) == []


def test_no_movie_appears_twice():
    pool = [candidate(i, ((G.COMEDY,), (G.ROMANCE,))[i % 2]) for i in range(100)]

    deck = ids(rerank(pool, deck_id=DECK))

    assert len(deck) == len(set(deck))


# --- diversity ---


def test_no_more_than_two_in_a_row_from_one_genre():
    pool = [ranked(i, G.COMEDY, 0.9 - i / 100) for i in range(1, 6)]
    pool.append(ranked(50, G.DRAMA, 0.1))

    deck = diversify(pool, size=30)

    # The drama jumps ahead of the 3rd comedy; the last comedy fills in at the
    # end because nothing else is left.
    assert ids(deck) == [1, 2, 50, 3, 4, 5]


def test_a_genre_is_capped_at_40_percent():
    pool = [ranked(i, G.COMEDY, 1 - i / 1000) for i in range(1, 30)]
    pool += [ranked(100 + i, G.ROMANCE if i % 2 else G.FAMILY, 0.1) for i in range(30)]

    deck = diversify(pool, size=30)

    assert Counter(movie.main_genre for movie in deck)[G.COMEDY] == 12


def test_rules_hold_across_a_realistic_deck():
    genres = [G.COMEDY] * 6 + [G.ROMANCE, G.FAMILY, G.ANIMATION, G.DRAMA]
    pool = [ranked(i, genres[i % len(genres)], 1 - i / 1000) for i in range(300)]

    deck = diversify(pool, size=30)
    mains = [movie.main_genre for movie in deck]

    assert len(deck) == 30
    assert max(Counter(mains).values()) <= 12
    assert all(
        not (a == b == c) for a, b, c in zip(mains, mains[1:], mains[2:], strict=False)
    )


def test_variety_takes_the_best_of_the_other_genres():
    pool = [
        ranked(1, G.COMEDY, 0.9),
        ranked(2, G.COMEDY, 0.8),
        ranked(3, G.COMEDY, 0.7),
        ranked(5, G.ROMANCE, 0.5),
        ranked(4, G.DRAMA, 0.3),
    ]

    assert ids(diversify(pool, size=30)) == [1, 2, 5, 3, 4]


def test_rules_give_way_when_the_pool_has_no_variety():
    pool = [ranked(i, G.COMEDY, 1 - i / 100) for i in range(10)]

    deck = diversify(pool, size=5)

    assert ids(deck) == [0, 1, 2, 3, 4]


def test_movies_without_genres_are_never_held_back():
    pool = [ranked(i, None, 1 - i / 100) for i in range(5)]

    assert ids(diversify(pool, size=5)) == [0, 1, 2, 3, 4]


def test_a_tiny_deck_still_allows_one_per_genre():
    pool = [ranked(1, G.COMEDY, 0.9), ranked(2, G.DRAMA, 0.1)]

    assert ids(diversify(pool, size=1)) == [1]
