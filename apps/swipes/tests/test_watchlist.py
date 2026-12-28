"""The watchlist: its model, and how swipes keep it up to date."""

from datetime import date
from typing import Any

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.catalog.selectors import mean_rating
from apps.catalog.tests.factories import make_genre, make_movie
from apps.recommendations.engine.moods import TMDBGenre as G
from apps.recommendations.models import DeckRequest
from apps.recommendations.selectors import candidate_movies
from apps.swipes import services
from apps.swipes.models import Swipe, WatchlistItem
from apps.users.tests.factories import make_user

pytestmark = pytest.mark.django_db

SWIPES = reverse("swipes:swipes")


@pytest.fixture
def movie():
    return make_movie("About Time")


@pytest.fixture
def client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


def swipe(client, movie: Any, decision: str) -> dict[str, Any]:
    payload = {"movie_id": movie.pk, "decision": decision}
    return client.post(SWIPES, payload, format="json").json()


# --- the model ---


def test_defaults_and_str(user, movie):
    item = WatchlistItem.objects.create(user=user, movie=movie)

    assert (item.source, item.watched_at) == ("solo", None)
    assert str(item) == f"{user}: {movie}"


def test_a_movie_is_on_a_watchlist_once(user, movie):
    WatchlistItem.objects.create(user=user, movie=movie)

    with pytest.raises(IntegrityError), transaction.atomic():
        WatchlistItem.objects.create(user=user, movie=movie, source="match")
    WatchlistItem.objects.create(user=make_user("other@example.com"), movie=movie)


def test_db_rejects_an_unknown_source(user, movie):
    with pytest.raises(IntegrityError), transaction.atomic():
        WatchlistItem.objects.create(user=user, movie=movie, source="friend")


def test_admin_pages_load(admin_client, user, movie):
    item = WatchlistItem.objects.create(user=user, movie=movie)

    for url in (
        reverse("admin:swipes_watchlistitem_changelist"),
        reverse("admin:swipes_watchlistitem_change", args=[item.pk]),
    ):
        assert admin_client.get(url).status_code == 200


# --- swipes ---


def test_a_like_adds_the_movie(client, user, movie):
    assert swipe(client, movie, "like")["added_to_watchlist"] is True

    item = user.watchlist.get()
    assert (item.movie, item.source) == (movie, "solo")


@pytest.mark.parametrize("decision", ["skip", "seen"])
def test_other_decisions_dont_add_it(client, movie, decision):
    assert swipe(client, movie, decision)["added_to_watchlist"] is False
    assert not WatchlistItem.objects.exists()


def test_liking_twice_adds_it_once(client, movie):
    swipe(client, movie, "like")

    assert swipe(client, movie, "like")["added_to_watchlist"] is False
    assert WatchlistItem.objects.count() == 1


@pytest.mark.parametrize("decision", ["skip", "seen"])
def test_changing_a_like_removes_it(client, movie, decision):
    swipe(client, movie, "like")
    swipe(client, movie, decision)

    assert not WatchlistItem.objects.exists()


def test_changing_a_skip_to_a_like_adds_it(client, movie):
    swipe(client, movie, "skip")

    assert swipe(client, movie, "like")["added_to_watchlist"] is True


@pytest.mark.parametrize(
    "item", [{"source": "match"}, {"source": "collection"}, {"watched_at": "now"}]
)
def test_matches_collections_and_watched_movies_stay(client, user, movie, item):
    swipe(client, movie, "like")
    changes = {k: timezone.now() if v == "now" else v for k, v in item.items()}
    user.watchlist.update(**changes)

    swipe(client, movie, "skip")

    assert user.watchlist.count() == 1


def test_a_like_keeps_the_original_source(client, user, movie):
    WatchlistItem.objects.create(user=user, movie=movie, source="match")

    assert swipe(client, movie, "like")["added_to_watchlist"] is False
    assert user.watchlist.get().source == "match"


def test_other_watchlists_are_untouched(client, movie):
    other = make_user("other@example.com")
    WatchlistItem.objects.create(user=other, movie=movie)
    swipe(client, movie, "like")
    swipe(client, movie, "skip")

    assert WatchlistItem.objects.get().user == other


def test_the_swipe_is_not_saved_if_the_watchlist_fails(user, movie, monkeypatch):
    def fail(**kwargs: Any) -> None:
        raise RuntimeError("database went away")

    monkeypatch.setattr(WatchlistItem.objects, "get_or_create", fail)

    with pytest.raises(RuntimeError):
        services.swipe_record(user, movie_id=movie.pk, decision="like")
    assert not Swipe.objects.exists()


# --- decks ---


def test_new_decks_leave_out_the_watchlist(user):
    comedy = make_genre("Comedy", tmdb_id=int(G.COMEDY))
    saved, other, later = (
        make_movie(title, vote_count=5000, release_date=date(2012, 1, 1))
        for title in ("Saved", "Other", "Later")
    )
    for m in (saved, other, later):
        m.genres.set([comedy])
    mean_rating()
    WatchlistItem.objects.create(user=user, movie=saved, source="match")
    deck = DeckRequest.objects.create(user=user, mood="cozy")
    # Saved after the deck was made: a rebuild must still give the same deck.
    WatchlistItem.objects.create(user=user, movie=later, source="match")

    assert {c.movie for c in candidate_movies(deck)} == {other, later}
