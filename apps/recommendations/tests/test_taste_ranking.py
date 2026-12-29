"""Taste in the deck: the profile moves movies up or down, and explains why."""

from typing import Any

import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from apps.catalog.tests.factories import make_genre, make_movie
from apps.recommendations import cache as deck_cache
from apps.recommendations.engine.moods import TMDBGenre as G
from apps.recommendations.models import DeckRequest, TasteProfile
from apps.users.tests.factories import make_user

pytestmark = pytest.mark.django_db

DECKS = reverse("recommendations:decks")
BECAUSE = "Because you like animation"


@pytest.fixture
def client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


@pytest.fixture
def catalog() -> dict[int, str]:
    """20 cozy movies, equal except for their second genre. Movie ID -> genre."""
    comedy = make_genre("Comedy", tmdb_id=int(G.COMEDY))
    animation = make_genre("Animation", tmdb_id=int(G.ANIMATION))
    family = make_genre("Family", tmdb_id=int(G.FAMILY))
    kinds = {}
    for i in range(20):
        genre = animation if i % 2 else family
        movie = make_movie(f"Movie {i}", vote_count=1000)
        movie.genres.set([comedy, genre])
        kinds[movie.pk] = genre.name
    return kinds


def set_taste(user, weights: dict[int, float]) -> None:
    TasteProfile.objects.update_or_create(
        user=user,
        defaults={
            "genre_weights": {str(int(g)): w for g, w in weights.items()},
            "computed_at": timezone.now(),
        },
    )


def create(client) -> dict[str, Any]:
    response = client.post(DECKS, {"mood": "cozy"}, format="json")
    assert response.status_code == 201
    return response.json()


def order(deck_id: str) -> list[int]:
    cached = deck_cache.cached_deck(deck_id)  # type: ignore[arg-type]
    assert cached is not None
    return [movie_id for movie_id, _ in cached]


def average_place(deck_id: str, kinds: dict[int, str], genre: str) -> float:
    places = [i for i, pk in enumerate(order(deck_id)) if kinds[pk] == genre]
    return sum(places) / len(places)


@pytest.mark.parametrize(("weight", "moves_up"), [(0.7, True), (-0.5, False)])
def test_taste_moves_a_genre_up_or_down(client, user, catalog, weight, moves_up):
    set_taste(user, {G.ANIMATION: weight})

    deck_id = create(client)["id"]

    animation = average_place(deck_id, catalog, "Animation")
    family = average_place(deck_id, catalog, "Family")
    assert (animation < family) is moves_up


def test_cards_say_when_taste_is_the_reason(client, user, catalog):
    set_taste(user, {G.ANIMATION: 1.0})

    cards = create(client)["cards"]

    for card in cards:
        liked = catalog[card["movie"]["id"]] == "Animation"
        # Taste adds 0.3 * 1.0 / 2 genres, which can beat the rating's part.
        assert BECAUSE not in card["reasons"] or liked
    assert any(BECAUSE in card["reasons"] for card in cards)


@pytest.mark.usefixtures("catalog")
def test_no_profile_means_no_taste(client):
    body = create(client)

    assert DeckRequest.objects.get().genre_weights == {}
    assert not any("Because" in r for card in body["cards"] for r in card["reasons"])


@pytest.mark.usefixtures("catalog")
def test_only_your_own_taste_counts(client):
    set_taste(make_user("other@example.com"), {G.ANIMATION: 1.0})

    create(client)

    assert DeckRequest.objects.get().genre_weights == {}


@pytest.mark.usefixtures("catalog")
def test_a_rebuilt_deck_keeps_the_taste_it_was_made_with(client, user):
    set_taste(user, {G.ANIMATION: 0.7})
    deck_id = create(client)["id"]
    before = deck_cache.cached_deck(deck_id)
    set_taste(user, {G.ANIMATION: -0.5, G.FAMILY: 0.7})
    cache.delete(deck_cache.deck_key(deck_id))

    client.get(reverse("recommendations:deck-cards", args=[deck_id]))

    assert deck_cache.cached_deck(deck_id) == before


def test_the_next_deck_uses_the_new_taste(client, user, catalog):
    set_taste(user, {G.ANIMATION: 0.7})
    first = create(client)["id"]
    set_taste(user, {G.ANIMATION: -0.5, G.FAMILY: 0.7})

    second = create(client)["id"]

    assert average_place(first, catalog, "Animation") < 9.5
    assert average_place(second, catalog, "Animation") > 9.5
