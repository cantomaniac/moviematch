"""The whole loop (US-3.5): swipe, let the profile update, get a better deck."""

from typing import Any

import pytest
from django.urls import reverse

from apps.catalog.models import Genre
from apps.catalog.tests.factories import make_genre, make_movie
from apps.recommendations import cache as deck_cache
from apps.recommendations import tasks
from apps.recommendations.engine import ranking
from apps.recommendations.engine.moods import TMDBGenre as G

pytestmark = pytest.mark.django_db

# The "thrilling" mood scores none of these, so only taste tells them apart.
SECOND_GENRES = (G.SCIENCE_FICTION, G.DRAMA, G.HISTORY, G.WAR)


@pytest.fixture(autouse=True)
def no_shuffle(monkeypatch):
    # By luck, the first deck could already hold the most sci-fi a deck allows.
    monkeypatch.setattr(ranking, "jitter", lambda deck_id, movie_id: 0.0)


@pytest.fixture
def client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


@pytest.fixture
def genres() -> dict[int, Genre]:
    return {
        g: make_genre(g.name.title(), tmdb_id=int(g))
        for g in (G.THRILLER, *SECOND_GENRES)
    }


@pytest.fixture
def sci_fi_ids(genres) -> set[int]:
    """80 equally good thrillers, a quarter of them sci-fi. Returns those."""
    ids = set()
    for i in range(80):
        second = SECOND_GENRES[i % len(SECOND_GENRES)]
        movie = make_movie(f"Movie {i}", vote_count=1000)
        movie.genres.set([genres[G.THRILLER], genres[second]])
        if second == G.SCIENCE_FICTION:
            ids.add(movie.pk)
    return ids


def swipe_ten_sci_fi(client, genres, decision: str) -> None:
    # Too few votes to be in any deck: only their genre can change the next one.
    movies = [make_movie(f"Swiped {i}", vote_count=50) for i in range(10)]
    for movie in movies:
        movie.genres.set([genres[G.SCIENCE_FICTION]])
        payload = {"movie_id": movie.pk, "decision": decision}
        response = client.post(reverse("swipes:swipes"), payload, format="json")
        assert response.status_code == 201


def new_deck(client) -> list[int]:
    url = reverse("recommendations:decks")
    body: dict[str, Any] = client.post(url, {"mood": "thrilling"}, format="json").json()
    cached = deck_cache.cached_deck(body["id"])
    assert cached is not None
    assert len(cached) == 30
    return [movie_id for movie_id, _ in cached]


def share(deck: list[int], movie_ids: set[int]) -> float:
    return sum(movie_id in movie_ids for movie_id in deck) / len(deck)


@pytest.mark.parametrize(("decision", "goes_up"), [("like", True), ("skip", False)])
def test_ten_swipes_change_the_share_of_a_genre(
    client, user, genres, sci_fi_ids, decision, goes_up
):
    before = share(new_deck(client), sci_fi_ids)

    swipe_ten_sci_fi(client, genres, decision)
    tasks.update_taste_profile(user.pk)  # what the worker does 10 s later

    after = share(new_deck(client), sci_fi_ids)
    assert after != before
    assert (after > before) is goes_up


def test_ten_seen_movies_change_nothing(client, user, genres, sci_fi_ids):
    swipe_ten_sci_fi(client, genres, "seen")
    tasks.update_taste_profile(user.pk)

    new_deck(client)

    assert user.taste_profile.swipe_count == 10
    assert user.deck_requests.get().genre_weights == {}
