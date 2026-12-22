from typing import Any

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.catalog.tests.factories import make_movie
from apps.recommendations.models import DeckRequest
from apps.swipes.models import Decision, Swipe
from apps.users.tests.factories import make_user

pytestmark = pytest.mark.django_db


@pytest.fixture
def movie():
    return make_movie("About Time")


def swipe(user: Any, movie: Any, **extra: Any) -> Swipe:
    return Swipe.objects.create(user=user, movie=movie, **{"decision": "like", **extra})


def test_a_swipe_records_the_decision(user, movie):
    s = swipe(user, movie, decision=Decision.SEEN)
    s.refresh_from_db()

    assert (s.user, s.movie, s.decision) == (user, movie, "seen")
    assert s.deck is None
    assert s.created_at is not None


def test_decisions_are_like_skip_and_seen():
    assert Decision.values == ["like", "skip", "seen"]


def test_str(user, movie):
    assert str(swipe(user, movie, decision=Decision.SEEN)) == (
        f"{user} already seen: {movie}"
    )


def test_one_swipe_per_user_and_movie(user, movie):
    swipe(user, movie)

    with pytest.raises(IntegrityError), transaction.atomic():
        swipe(user, movie, decision=Decision.SKIP)
    assert Swipe.objects.count() == 1


def test_other_users_can_swipe_the_same_movie(user, movie):
    swipe(user, movie)
    swipe(make_user("other@example.com"), movie)

    assert Swipe.objects.count() == 2


def test_a_user_can_swipe_other_movies(user, movie):
    swipe(user, movie)
    swipe(user, make_movie("Up"))

    assert user.swipes.count() == 2


def test_db_rejects_an_unknown_decision(user, movie):
    with pytest.raises(IntegrityError), transaction.atomic():
        swipe(user, movie, decision="love")


def test_newest_first(user, movie):
    older = swipe(user, movie)
    newer = swipe(user, make_movie("Up"))

    assert list(user.swipes.all()) == [newer, older]


def test_updating_a_swipe_moves_it_to_the_front(user, movie):
    first = swipe(user, movie)
    second = swipe(user, make_movie("Up"))

    first.decision = Decision.SKIP
    first.save()

    assert list(user.swipes.all()) == [first, second]


def test_swipes_go_with_the_user(user, movie):
    swipe(user, movie)

    user.delete()

    assert not Swipe.objects.exists()


def test_swipes_go_with_the_movie(user, movie):
    swipe(user, movie)

    movie.delete()

    assert not Swipe.objects.exists()


def test_swipes_outlive_their_deck(user, movie):
    deck = DeckRequest.objects.create(user=user, mood="cozy")
    s = swipe(user, movie, deck=deck)

    deck.delete()
    s.refresh_from_db()

    assert s.deck is None


def test_a_deck_knows_its_swipes(user, movie):
    deck = DeckRequest.objects.create(user=user, mood="cozy")
    s = swipe(user, movie, deck=deck)

    assert list(deck.swipes.all()) == [s]


def test_admin_list_and_detail_pages_load(admin_client, user, movie):
    s = swipe(user, movie)

    listing = admin_client.get(reverse("admin:swipes_swipe_changelist"))
    detail = admin_client.get(reverse("admin:swipes_swipe_change", args=[s.pk]))

    assert listing.status_code == 200
    assert detail.status_code == 200
    assert "About Time" in listing.content.decode()
