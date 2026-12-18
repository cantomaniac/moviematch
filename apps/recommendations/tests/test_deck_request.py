import uuid
from decimal import Decimal
from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.recommendations.engine.moods import MOODS
from apps.recommendations.models import DeckRequest
from apps.recommendations.questionnaire import ERAS, Era

pytestmark = pytest.mark.django_db


def make_deck(user: Any, **extra: Any) -> DeckRequest:
    return DeckRequest.objects.create(user=user, **{"mood": "cozy", **extra})


def assert_rejected_by_db(user: Any, **fields: Any) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        make_deck(user, **fields)


# --- defaults and basics ---


def test_defaults_mean_no_extra_filters(user):
    deck = make_deck(user)
    deck.refresh_from_db()

    assert deck.era == Era.ANY
    assert deck.max_runtime is None
    assert deck.min_rating is None
    assert deck.only_my_services is False
    assert deck.language == ""
    assert deck.created_at is not None


def test_id_is_a_random_uuid(user):
    first, second = make_deck(user), make_deck(user)

    assert isinstance(first.pk, uuid.UUID)
    assert first.pk.version == 4
    assert first.pk != second.pk


def test_all_answers_are_saved(user):
    deck = make_deck(
        user,
        mood="thrilling",
        era=Era.MODERN,
        max_runtime=120,
        min_rating=Decimal("7.5"),
        only_my_services=True,
        language="ko",
    )
    deck.refresh_from_db()

    assert (deck.mood, deck.era, deck.max_runtime) == ("thrilling", "modern", 120)
    assert deck.min_rating == Decimal("7.5")
    assert deck.only_my_services is True
    assert deck.language == "ko"


def test_str_names_the_mood_and_user(user):
    assert str(make_deck(user)) == f"Cozy deck for {user}"


def test_newest_deck_comes_first(user):
    older, newer = make_deck(user), make_deck(user)

    assert list(user.deck_requests.all()) == [newer, older]


def test_decks_go_when_the_user_is_deleted(user):
    make_deck(user)

    user.delete()

    assert not DeckRequest.objects.exists()


# --- choices come from the questionnaire constants ---


def test_mood_choices_are_the_questionnaire_moods():
    field = DeckRequest._meta.get_field("mood")

    assert [key for key, _ in field.flatchoices] == [mood.key for mood in MOODS]


def test_era_choices_are_the_questionnaire_eras():
    field = DeckRequest._meta.get_field("era")

    assert [key for key, _ in field.flatchoices] == [option.key for option in ERAS]


@pytest.mark.parametrize("mood", [mood.key for mood in MOODS])
def test_every_mood_can_be_saved(user, mood):
    assert make_deck(user, mood=mood).mood == mood


def test_full_clean_rejects_an_unknown_mood(user):
    deck = DeckRequest(user=user, mood="sleepy")

    with pytest.raises(ValidationError) as exc:
        deck.full_clean()

    assert "mood" in exc.value.message_dict


# --- the database rejects impossible values, even past full_clean ---


def test_db_rejects_an_unknown_mood(user):
    assert_rejected_by_db(user, mood="sleepy")


def test_db_rejects_an_unknown_era(user):
    assert_rejected_by_db(user, era="future")


def test_db_rejects_a_zero_runtime(user):
    assert_rejected_by_db(user, max_runtime=0)


@pytest.mark.parametrize("rating", [Decimal("-0.1"), Decimal("10.1")])
def test_db_rejects_a_rating_outside_0_to_10(user, rating):
    assert_rejected_by_db(user, min_rating=rating)


@pytest.mark.parametrize("rating", [Decimal("0.0"), Decimal("10.0")])
def test_rating_edges_are_allowed(user, rating):
    assert make_deck(user, min_rating=rating).min_rating == rating


# --- admin ---


def test_admin_list_and_detail_pages_load(admin_client, user):
    deck = make_deck(user)

    listing = admin_client.get(reverse("admin:recommendations_deckrequest_changelist"))
    detail = admin_client.get(
        reverse("admin:recommendations_deckrequest_change", args=[deck.pk])
    )

    assert listing.status_code == 200
    assert detail.status_code == 200
    assert str(deck.pk) in listing.content.decode()
