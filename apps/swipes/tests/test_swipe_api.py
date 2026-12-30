"""POST /swipes/, and how swipes keep movies out of decks."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import structlog
from django.core.exceptions import ValidationError
from django.urls import reverse
from rest_framework.throttling import ScopedRateThrottle

from apps.catalog.selectors import mean_rating
from apps.catalog.tests.factories import make_genre, make_movie
from apps.recommendations.engine.moods import TMDBGenre as G
from apps.recommendations.models import DeckRequest
from apps.swipes.models import Swipe
from apps.swipes.services import swipe_record
from apps.users.tests.factories import make_user

pytestmark = pytest.mark.django_db

SWIPES = reverse("swipes:swipes")
DECKS = reverse("recommendations:decks")


def cards_url(deck_id: Any, limit: int = 30) -> str:
    return f"{reverse('recommendations:deck-cards', args=[deck_id])}?limit={limit}"


@pytest.fixture
def catalog():
    """50 cozy-ish movies: more than one deck's worth."""
    comedy = make_genre("Comedy", tmdb_id=int(G.COMEDY))
    family = make_genre("Family", tmdb_id=int(G.FAMILY))
    drama = make_genre("Drama", tmdb_id=int(G.DRAMA))
    movies = []
    for i in range(50):
        m = make_movie(
            f"Movie {i}",
            vote_count=1000 + i * 37,
            vote_average=Decimal(f"{6 + (i % 25) / 10:.1f}"),
            popularity=3.0 + i,
            runtime=100,
            release_date=date(2012, 1, 1),
        )
        m.genres.set([(comedy, family), (comedy,), (drama,)][i % 3])
        movies.append(m)
    mean_rating()
    return movies


@pytest.fixture
def movie():
    return make_movie("About Time", vote_count=5000)


@pytest.fixture
def client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


def swipe(client, movie_id: int, decision: str = "like", **extra: Any):
    return client.post(
        SWIPES, {"movie_id": movie_id, "decision": decision, **extra}, format="json"
    )


def new_deck(client) -> dict[str, Any]:
    return client.post(DECKS, {"mood": "cozy"}, format="json").json()


def deck_ids(body: dict[str, Any]) -> list[int]:
    return [card["movie"]["id"] for card in body["cards"]]


# --- recording a swipe ---


def test_login_required(api_client, movie):
    assert swipe(api_client, movie.pk).status_code == 401


def test_first_swipe_is_created(client, user, movie):
    response = swipe(client, movie.pk)

    assert response.status_code == 201
    assert response.json() == {
        "movie_id": movie.pk,
        "decision": "like",
        "deck_id": None,
        "added_to_watchlist": True,
    }
    assert Swipe.objects.get().user == user


@pytest.mark.parametrize("decision", ["like", "skip", "seen"])
def test_every_decision_is_accepted(client, movie, decision):
    assert swipe(client, movie.pk, decision).json()["decision"] == decision


def test_a_duplicate_swipe_stays_one_row(client, movie):
    swipe(client, movie.pk, "like")

    response = swipe(client, movie.pk, "like")

    assert response.status_code == 200
    assert Swipe.objects.count() == 1


def test_swiping_again_changes_the_decision(client, movie):
    swipe(client, movie.pk, "like")

    response = swipe(client, movie.pk, "seen")

    assert response.status_code == 200
    assert response.json()["decision"] == "seen"
    assert Swipe.objects.get().decision == "seen"


def test_other_users_swipes_are_separate(client, api_client, movie):
    swipe(client, movie.pk)
    other = make_user("other@example.com")
    api_client.force_authenticate(other)

    assert swipe(api_client, movie.pk).status_code == 201
    assert Swipe.objects.count() == 2


def test_the_deck_is_recorded(client, user, movie):
    deck = DeckRequest.objects.create(user=user, mood="cozy")

    response = swipe(client, movie.pk, deck_id=str(deck.pk))

    assert response.json()["deck_id"] == str(deck.pk)
    assert Swipe.objects.get().deck == deck


def test_changing_a_swipe_without_a_deck_keeps_the_deck(client, user, movie):
    deck = DeckRequest.objects.create(user=user, mood="cozy")
    swipe(client, movie.pk, "like", deck_id=str(deck.pk))

    response = swipe(client, movie.pk, "skip")

    assert response.json()["deck_id"] == str(deck.pk)
    assert Swipe.objects.get().deck == deck


@pytest.mark.usefixtures("catalog")
def test_a_deck_without_the_movie_isnt_linked_but_logged(client, user):
    deck = new_deck(client)
    stray = make_movie("Not in the deck")

    with structlog.testing.capture_logs() as logs:
        response = swipe(client, stray.pk, deck_id=deck["id"])

    assert response.status_code == 201  # the swipe itself still counts
    assert response.json()["deck_id"] is None
    [entry] = [log for log in logs if log["event"] == "swipe_not_in_deck"]
    assert entry["log_level"] == "warning"
    assert (entry["user_id"], entry["movie_id"], entry["deck_id"]) == (
        user.pk,
        stray.pk,
        deck["id"],
    )


@pytest.mark.usefixtures("catalog")
def test_a_card_from_the_deck_is_linked_without_a_log(client):
    deck = new_deck(client)

    with structlog.testing.capture_logs() as logs:
        response = swipe(client, deck_ids(deck)[0], deck_id=deck["id"])

    assert response.json()["deck_id"] == deck["id"]
    assert not [log for log in logs if log["event"] == "swipe_not_in_deck"]


def test_the_service_rejects_an_unknown_decision(user, movie):
    with pytest.raises(ValidationError) as error:
        swipe_record(user, movie_id=movie.pk, decision="love")

    assert "decision" in error.value.message_dict
    assert not Swipe.objects.exists()


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"decision": "like"}, "movie_id"),
        ({"movie_id": 0, "decision": "like"}, "movie_id"),
        ({"movie_id": 1}, "decision"),
        ({"movie_id": 1, "decision": "love"}, "decision"),
        ({"movie_id": 1, "decision": "like", "deck_id": "not-a-uuid"}, "deck_id"),
    ],
)
def test_invalid_input(client, payload, field):
    response = client.post(SWIPES, payload, format="json")

    assert response.status_code == 400
    assert field in response.json()["error"]["details"]


def test_unknown_movie(client):
    response = swipe(client, 999_999)

    assert response.status_code == 400
    assert response.json()["error"]["details"] == {"movie_id": ["Unknown movie."]}


def test_adult_movies_cant_be_swiped(client):
    hidden = make_movie("Hidden", adult=True)

    assert swipe(client, hidden.pk).status_code == 400


def test_someone_elses_deck_is_rejected(client, movie):
    theirs = DeckRequest.objects.create(
        user=make_user("other@example.com"), mood="cozy"
    )

    response = swipe(client, movie.pk, deck_id=str(theirs.pk))

    assert response.status_code == 400
    assert response.json()["error"]["details"] == {"deck_id": ["Unknown deck."]}
    assert not Swipe.objects.exists()


def test_an_unknown_deck_is_rejected(client, movie):
    assert swipe(client, movie.pk, deck_id=str(uuid.uuid4())).status_code == 400


def test_swipes_are_rate_limited_per_user(client, api_client, movie, monkeypatch):
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {"swipes": "2/min"})
    swipe(client, movie.pk)
    swipe(client, movie.pk)

    limited = swipe(client, movie.pk)
    api_client.force_authenticate(make_user("other@example.com"))
    other_user = swipe(api_client, movie.pk)

    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "throttled"
    assert "Retry-After" in limited.headers
    assert other_user.status_code == 201


def test_the_real_rate_is_120_a_minute(settings):
    assert settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]["swipes"] == "120/min"


def test_swipe_query_count(client, user, movie, django_assert_num_queries):
    deck = DeckRequest.objects.create(user=user, mood="cozy")

    # movie check, deck check, then select + insert for both the swipe and the
    # watchlist; the other 6 only open and release savepoints
    with django_assert_num_queries(12):
        swipe(client, movie.pk, deck_id=str(deck.pk))
    # changing it: the checks, select + update, delete from the watchlist,
    # and 2 for savepoints
    with django_assert_num_queries(7):
        swipe(client, movie.pk, "skip", deck_id=str(deck.pk))


# --- swipes and decks ---


@pytest.mark.usefixtures("catalog")
def test_a_swiped_movie_never_appears_in_the_next_deck(client):
    first = new_deck(client)
    swiped = deck_ids(first)[:3]
    for movie_id in swiped:
        swipe(client, movie_id, "skip", deck_id=first["id"])

    second = client.get(cards_url(new_deck(client)["id"])).json()

    assert not set(swiped) & set(deck_ids(second))


@pytest.mark.usefixtures("catalog")
def test_every_decision_keeps_a_movie_out_of_new_decks(client):
    first = deck_ids(new_deck(client))
    for movie_id, decision in zip(first, ["like", "skip", "seen"], strict=False):
        swipe(client, movie_id, decision)

    second = client.get(cards_url(new_deck(client)["id"])).json()

    assert not set(first[:3]) & set(deck_ids(second))


@pytest.mark.usefixtures("catalog")
def test_a_swiped_card_drops_out_of_its_deck(client):
    deck = new_deck(client)
    top = deck_ids(deck)[0]

    swipe(client, top, deck_id=deck["id"])
    after = client.get(cards_url(deck["id"], 10)).json()

    assert top not in deck_ids(after)
    assert deck_ids(after)[:9] == deck_ids(deck)[1:10]
    assert after["remaining"] == deck["size"] - 1 - 10


@pytest.mark.usefixtures("catalog")
def test_after_swiping_a_page_you_get_the_following_cards(client):
    deck = new_deck(client)
    for movie_id in deck_ids(deck):
        swipe(client, movie_id, "skip", deck_id=deck["id"])

    following = client.get(cards_url(deck["id"], 10)).json()

    assert not set(deck_ids(deck)) & set(deck_ids(following))
    assert following["remaining"] == deck["size"] - 20


@pytest.mark.usefixtures("catalog")
def test_a_fully_swiped_deck_is_empty(client):
    deck = new_deck(client)
    for movie_id in deck_ids(client.get(cards_url(deck["id"])).json()):
        swipe(client, movie_id, "skip")

    done = client.get(cards_url(deck["id"])).json()

    assert (done["cards"], done["remaining"]) == ([], 0)


@pytest.mark.usefixtures("catalog")
def test_a_rebuilt_deck_ignores_swipes_made_in_it(client):
    from django.core.cache import cache

    from apps.recommendations import cache as deck_cache

    deck = new_deck(client)
    order_before = deck_cache.cached_deck(deck["id"])
    swipe(client, deck_ids(deck)[0], deck_id=deck["id"])
    cache.delete(deck_cache.deck_key(deck["id"]))

    client.get(cards_url(deck["id"]))

    # Same deck: the swiped card is still in its place, just hidden.
    assert deck_cache.cached_deck(deck["id"]) == order_before
