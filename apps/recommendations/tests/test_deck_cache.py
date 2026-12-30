"""The deck cache: POST /decks/ stores the order, GET /cards/ reads it."""

import pickle
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from django.core.cache import cache
from django.urls import reverse

from apps.catalog.selectors import mean_rating
from apps.catalog.tests.factories import (
    make_availability,
    make_genre,
    make_movie,
    make_provider,
)
from apps.recommendations import cache as deck_cache
from apps.recommendations import selectors
from apps.recommendations.engine.moods import TMDBGenre as G

pytestmark = pytest.mark.django_db

DECKS = reverse("recommendations:decks")


def cards_url(deck_id: Any, limit: int = 30) -> str:
    return f"{reverse('recommendations:deck-cards', args=[deck_id])}?limit={limit}"


@pytest.fixture
def catalog():
    comedy = make_genre("Comedy", tmdb_id=int(G.COMEDY))
    family = make_genre("Family", tmdb_id=int(G.FAMILY))
    drama = make_genre("Drama", tmdb_id=int(G.DRAMA))
    movies = []
    for i in range(40):
        m = make_movie(
            f"Movie {i}",
            vote_count=1000 + i * 50,
            vote_average=Decimal(f"{6 + (i % 20) / 10:.1f}"),
            popularity=5.0 + i,
            runtime=95,
            release_date=date(2010, 1, 1),
        )
        m.genres.set([(comedy, family), (comedy,), (drama,)][i % 3])
        movies.append(m)
    mean_rating()
    return movies


@pytest.fixture
def client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


def create(client) -> dict[str, Any]:
    return client.post(DECKS, {"mood": "cozy"}, format="json").json()


def ids(cards: list[dict[str, Any]]) -> list[int]:
    return [card["movie"]["id"] for card in cards]


@pytest.mark.usefixtures("catalog")
def test_creating_a_deck_caches_its_order_and_reasons(client):
    body = create(client)

    cached = deck_cache.cached_deck(body["id"])

    assert cached is not None
    assert len(cached) == body["size"] == 30
    assert [movie_id for movie_id, _ in cached][:10] == ids(body["cards"])
    assert [list(reasons) for _, reasons in cached][:10] == [
        card["reasons"] for card in body["cards"]
    ]


@pytest.mark.usefixtures("catalog")
def test_cards_come_from_the_cache_without_rebuilding(client, monkeypatch):
    body = create(client)

    def no_rebuild(*args: Any, **kwargs: Any) -> None:  # pragma: no cover
        raise AssertionError("the deck was rebuilt")

    monkeypatch.setattr(selectors, "candidate_movies", no_rebuild)
    response = client.get(cards_url(body["id"]))

    assert response.status_code == 200
    assert ids(response.json()["cards"])[:10] == ids(body["cards"])


@pytest.mark.usefixtures("catalog")
def test_an_expired_deck_is_rebuilt_the_same_and_cached_again(client):
    body = create(client)
    first = deck_cache.cached_deck(body["id"])
    cache.delete(deck_cache.deck_key(body["id"]))

    rebuilt = client.get(cards_url(body["id"])).json()

    assert ids(rebuilt["cards"])[:10] == ids(body["cards"])
    assert deck_cache.cached_deck(body["id"]) == first


@pytest.mark.parametrize("expired", [False, True])
def test_changing_your_services_or_country_leaves_the_deck_alone(
    client, user, catalog, expired
):
    netflix = make_provider("Netflix")
    for m in catalog:
        make_availability(m, netflix, country="PL")
    user.country = "PL"
    user.save()
    user.streaming_services.set([netflix])
    answers = {"mood": "cozy", "only_my_services": True}
    body = client.post(DECKS, answers, format="json").json()
    before = client.get(cards_url(body["id"])).json()

    user.streaming_services.clear()
    user.country = "US"
    user.save()
    if expired:
        cache.delete(deck_cache.deck_key(body["id"]))

    after = client.get(cards_url(body["id"])).json()
    assert after == before
    assert len(after["cards"]) == 30
    assert after["cards"][0]["movie"]["available_on"]


def test_a_deck_is_kept_for_two_hours(client, monkeypatch, catalog):
    stored: dict[str, Any] = {}

    def spy(key: str, value: Any, timeout: int) -> None:
        stored.update(key=key, timeout=timeout)

    monkeypatch.setattr(deck_cache.cache, "set", spy)
    body = create(client)

    assert stored == {"key": f"deck:{body['id']}", "timeout": 2 * 60 * 60}


@pytest.mark.usefixtures("catalog")
def test_cached_values_are_plain_data(client):
    body = create(client)

    raw = cache.get(deck_cache.deck_key(body["id"]))

    assert isinstance(raw, list)
    assert all(
        isinstance(movie_id, int) and all(isinstance(r, str) for r in reasons)
        for movie_id, reasons in raw
    )
    # A deploy must be able to read what the old code stored.
    assert pickle.loads(pickle.dumps(raw)) == raw  # noqa: S301  # our own data


def test_a_movie_removed_since_the_deck_was_built_is_skipped(client, catalog):
    body = create(client)
    gone = body["cards"][0]["movie"]["id"]
    next(m for m in catalog if m.pk == gone).delete()

    cards = client.get(cards_url(body["id"])).json()["cards"]

    assert gone not in ids(cards)
    assert len(cards) == 29


def test_unknown_deck_has_no_cache():
    assert deck_cache.cached_deck(uuid.uuid4()) is None


@pytest.mark.usefixtures("catalog")
def test_reading_cards_costs_the_same_for_any_page(client, django_assert_num_queries):
    deck_id = create(client)["id"]

    for limit in (1, 10, 30):
        # deck, swiped, movies, genres (no services: no streams)
        with django_assert_num_queries(4):
            client.get(cards_url(deck_id, limit))


# --- admin ---


def admin_page(admin_client, deck_id: Any) -> str:
    url = reverse("admin:recommendations_deckrequest_change", args=[deck_id])
    response = admin_client.get(url)
    assert response.status_code == 200
    return response.content.decode()


@pytest.mark.usefixtures("catalog")
def test_admin_lists_the_decks_movies(client, admin_client):
    body = create(client)

    page = admin_page(admin_client, body["id"])

    assert page.count("<li>Movie ") == 30
    assert body["cards"][0]["reasons"][0] in page


def test_admin_says_when_a_deck_is_empty(client, admin_client):
    assert "No movies match" in admin_page(admin_client, create(client)["id"])


def test_admin_add_page_loads(admin_client):
    url = reverse("admin:recommendations_deckrequest_add")

    assert admin_client.get(url).status_code == 200
