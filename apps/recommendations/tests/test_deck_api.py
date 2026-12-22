"""POST /decks/ and GET /decks/{id}/cards/."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from django.urls import reverse

from apps.catalog.selectors import mean_rating
from apps.catalog.tests.factories import (
    make_availability,
    make_genre,
    make_movie,
    make_provider,
)
from apps.recommendations.engine.moods import TMDBGenre as G
from apps.recommendations.models import DeckRequest
from apps.recommendations.questionnaire import LANGUAGES
from apps.users.tests.factories import make_user

pytestmark = pytest.mark.django_db

DECKS = reverse("recommendations:decks")


def cards_url(deck_id: Any, limit: int | None = None) -> str:
    url = reverse("recommendations:deck-cards", args=[deck_id])
    return f"{url}?limit={limit}" if limit else url


@pytest.fixture
def netflix():
    return make_provider("Netflix")


@pytest.fixture
def catalog(netflix):
    """40 watchable movies in a few cozy genre mixes; every 4th on Netflix."""
    genres = {g: make_genre(g.name.title(), tmdb_id=int(g)) for g in G}
    mixes = [
        (G.COMEDY, G.FAMILY),
        (G.ANIMATION, G.FAMILY),
        (G.COMEDY, G.ROMANCE),
        (G.DRAMA, G.ROMANCE),
        (G.FANTASY, G.ADVENTURE),
    ]
    movies = []
    for i in range(40):
        m = make_movie(
            f"Movie {i}",
            vote_count=500 + i * 100,
            vote_average=Decimal(f"{6 + (i % 25) / 10:.1f}"),
            popularity=5.0 + i,
            runtime=90 + i,
            release_date=date(2000 + i % 20, 1, 1),
            original_language="en",
        )
        m.genres.set([genres[g] for g in mixes[i % len(mixes)]])
        if i % 4 == 0:
            make_availability(m, netflix)
        movies.append(m)
    return movies


@pytest.fixture
def client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


def create(client, **answers: Any):
    return client.post(DECKS, {"mood": "cozy", **answers}, format="json")


# --- POST /decks/ ---


def test_login_required(api_client):
    assert api_client.post(DECKS, {"mood": "cozy"}, format="json").status_code == 401


def test_creates_a_deck_with_the_first_ten_cards(client, user, catalog):
    response = create(client)

    assert response.status_code == 201
    body = response.json()
    deck = DeckRequest.objects.get(pk=body["id"])
    assert deck.user == user
    assert body["size"] == 30
    assert len(body["cards"]) == 10
    assert body["remaining"] == 20
    assert list(body) == ["id", "size", "cards", "remaining"]  # the ID on top


def test_card_shape_matches_the_spec(client, user, netflix, catalog):
    user.streaming_services.add(netflix)

    card = next(c for c in create(client, only_my_services=True).json()["cards"])

    assert set(card) == {"movie", "reasons"}
    assert set(card["movie"]) == {
        "id",
        "title",
        "year",
        "runtime",
        "rating",
        "vote_count",
        "poster_url",
        "genres",
        "available_on",
    }
    assert card["movie"]["available_on"] == [
        {
            "provider": {"id": netflix.pk, "name": "Netflix", "logo_url": None},
            "kind": "flatrate",
        }
    ]
    assert 2 <= len(card["reasons"]) <= 3
    assert card["reasons"][-1] == "On Netflix"


def test_available_on_lists_only_the_users_services(client, user, netflix, catalog):
    other = make_provider("Max")
    make_availability(catalog[0], other)

    cards = create(client).json()["cards"]

    assert all(card["movie"]["available_on"] == [] for card in cards)


def test_answers_are_saved(client, user, catalog):
    body = create(
        client,
        mood="romantic",
        era="modern",
        max_runtime=120,
        min_rating="6.5",
        language="en",
    ).json()

    deck = DeckRequest.objects.get(pk=body["id"])
    assert (deck.mood, deck.era, deck.max_runtime) == ("romantic", "modern", 120)
    assert deck.min_rating == Decimal("6.5")
    assert deck.language == "en"
    assert deck.only_my_services is False


def test_only_mood_is_required(client, catalog):
    deck = DeckRequest.objects.get(pk=create(client).json()["id"])

    assert (deck.era, deck.max_runtime, deck.min_rating, deck.language) == (
        "any",
        None,
        None,
        "",
    )


def test_answers_filter_the_deck(client, catalog):
    body = create(client, max_runtime=120, min_rating="7.5").json()

    movies = [card["movie"] for card in body["cards"]]
    assert movies
    assert all(m["runtime"] <= 120 and m["rating"] >= 7.5 for m in movies)


@pytest.mark.parametrize(
    ("answers", "field"),
    [
        ({"mood": "sleepy"}, "mood"),
        ({"era": "future"}, "era"),
        ({"max_runtime": 100}, "max_runtime"),
        ({"min_rating": "10.5"}, "min_rating"),
        ({"min_rating": "-1"}, "min_rating"),
        ({"language": "english"}, "language"),
        ({"language": "zz"}, "language"),
    ],
)
def test_invalid_answers_are_rejected(client, answers, field):
    response = create(client, **answers)

    assert response.status_code == 400
    assert field in response.json()["error"]["details"]
    assert not DeckRequest.objects.exists()


def test_mood_is_required(client):
    response = client.post(DECKS, {}, format="json")

    assert response.status_code == 400
    assert "mood" in response.json()["error"]["details"]


def test_every_questionnaire_language_is_accepted(client):
    for option in LANGUAGES:
        assert create(client, language=option.key).status_code == 201


def test_no_runtime_limit_is_allowed(client, catalog):
    assert create(client, max_runtime=None).status_code == 201


def test_only_my_services_needs_saved_services(client):
    response = create(client, only_my_services=True)

    assert response.status_code == 400
    details = response.json()["error"]["details"]
    assert "Pick your streaming services first" in details["only_my_services"][0]
    assert not DeckRequest.objects.exists()


def test_only_my_services_keeps_movies_on_them(client, user, netflix, catalog):
    user.streaming_services.add(netflix)

    body = create(client, only_my_services=True).json()

    assert body["size"] == 10  # every 4th of 40
    assert all(c["movie"]["available_on"] for c in body["cards"])


def test_an_empty_catalog_gives_an_empty_deck(client):
    body = create(client).json()

    assert (body["size"], body["cards"], body["remaining"]) == (0, [], 0)


def test_nothing_remains_when_the_deck_fits_in_one_page(client, user, netflix, catalog):
    user.streaming_services.add(netflix)

    body = create(client, only_my_services=True).json()

    assert body["remaining"] == 0


# --- GET /decks/{id}/cards/ ---


def test_cards_come_in_the_same_order_as_the_deck(client, catalog):
    created = create(client).json()

    again = client.get(cards_url(created["id"], 30)).json()

    first_ids = [c["movie"]["id"] for c in created["cards"]]
    assert [c["movie"]["id"] for c in again["cards"]][:10] == first_ids
    assert len(again["cards"]) == 30
    assert again["remaining"] == 0


def test_cards_default_to_ten(client, catalog):
    deck_id = create(client).json()["id"]

    body = client.get(cards_url(deck_id)).json()

    assert len(body["cards"]) == 10
    assert body["remaining"] == 20


@pytest.mark.parametrize("limit", [0, 31, "ten"])
def test_limit_must_be_1_to_30(client, catalog, limit):
    deck_id = create(client).json()["id"]

    response = client.get(f"{cards_url(deck_id)}?limit={limit}")

    assert response.status_code == 400
    assert "limit" in response.json()["error"]["details"]


def test_someone_elses_deck_is_not_found(client, api_client, catalog):
    deck_id = create(client).json()["id"]
    api_client.force_authenticate(make_user("other@example.com"))

    response = api_client.get(cards_url(deck_id))

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_an_unknown_deck_is_not_found(client):
    assert client.get(cards_url(uuid.uuid4())).status_code == 404


def test_cards_need_a_login(api_client, user):
    deck = DeckRequest.objects.create(user=user, mood="cozy")

    assert api_client.get(cards_url(deck.pk)).status_code == 401


# --- query counts: flat, whatever the deck size ---


@pytest.fixture
def warm_mean():
    mean_rating()  # cached in production nearly all the time


@pytest.mark.usefixtures("catalog", "warm_mean")
def test_create_query_count(client, django_assert_num_queries):
    # insert, services, scores, movies, genres (no services: no streams query)
    with django_assert_num_queries(5):
        create(client)


@pytest.mark.usefixtures("catalog", "warm_mean")
def test_create_with_my_services_adds_one_check(
    client, user, netflix, django_assert_num_queries
):
    user.streaming_services.add(netflix)

    with django_assert_num_queries(7):
        create(client, only_my_services=True)


@pytest.mark.usefixtures("catalog", "warm_mean")
def test_cards_query_count(client, user, netflix, django_assert_num_queries):
    user.streaming_services.add(netflix)
    deck_id = create(client).json()["id"]

    # deck, services, movies, genres, streams; the order comes from the cache
    with django_assert_num_queries(5):
        client.get(cards_url(deck_id, 30))


@pytest.mark.usefixtures("warm_mean")
def test_query_count_doesnt_grow_with_the_catalog(client, django_assert_num_queries):
    genre = make_genre("Comedy", tmdb_id=int(G.COMEDY))
    for i in range(80):
        make_movie(f"Extra {i}", vote_count=1000).genres.add(genre)

    with django_assert_num_queries(5):
        create(client)
