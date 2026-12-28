"""Taste: the formula, the profile, and the task that keeps it up to date."""

from datetime import timedelta
from typing import Any

import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from apps.catalog.tests.factories import make_genre, make_movie
from apps.recommendations import services, tasks
from apps.recommendations.engine.moods import TMDBGenre as G
from apps.recommendations.engine.taste import GenreSignal, decay, genre_weights
from apps.recommendations.models import TasteProfile
from apps.swipes.models import Swipe
from apps.swipes.services import swipe_record
from apps.users.tests.factories import make_user

SCI_FI, COMEDY, DRAMA = int(G.SCIENCE_FICTION), int(G.COMEDY), int(G.DRAMA)


def signals(genre: int, *, likes=0, skips=0, age_days=0.0) -> list[GenreSignal]:
    return [
        GenreSignal(genre, liked=liked, age_days=age_days)
        for liked, n in ((True, likes), (False, skips))
        for _ in range(n)
    ]


# --- the formula ---


@pytest.mark.parametrize(("likes", "weight"), [(1, 0.167), (5, 0.5), (10, 0.667)])
def test_more_likes_give_a_stronger_weight(likes, weight):
    assert genre_weights(signals(SCI_FI, likes=likes)) == {SCI_FI: weight}


def test_skips_count_half_as_much_as_likes():
    assert genre_weights(signals(SCI_FI, skips=5)) == {SCI_FI: -0.25}
    assert genre_weights(signals(SCI_FI, likes=1, skips=2)) == {SCI_FI: 0.0}


def test_weights_stay_in_range():
    assert 0.99 < genre_weights(signals(SCI_FI, likes=5000))[SCI_FI] <= 1
    assert -0.5 <= genre_weights(signals(SCI_FI, skips=5000))[SCI_FI] < -0.49


def test_genres_are_independent():
    weights = genre_weights(signals(SCI_FI, likes=5) + signals(DRAMA, skips=5))

    assert weights == {DRAMA: -0.25, SCI_FI: 0.5}


def test_a_swipe_loses_half_its_say_every_90_days():
    assert decay(0) == 1
    assert decay(90) == pytest.approx(0.5)
    assert decay(180) == pytest.approx(0.25)
    assert decay(-1) == 1  # clocks can disagree


def test_recent_swipes_outweigh_old_ones():
    old_likes = signals(SCI_FI, likes=5, age_days=360)

    assert genre_weights(old_likes + signals(SCI_FI, skips=5))[SCI_FI] < 0


def test_no_swipes_no_weights():
    assert genre_weights([]) == {}


# --- the profile ---


@pytest.fixture
def genres(db):
    return {
        SCI_FI: make_genre("Sci-Fi", tmdb_id=SCI_FI),
        COMEDY: make_genre("Comedy", tmdb_id=COMEDY),
    }


def swiped(user, title: str, decision: str, genres: list[Any], days_ago=0) -> Swipe:
    movie = make_movie(title)
    movie.genres.set(genres)
    swipe = Swipe.objects.create(user=user, movie=movie, decision=decision)
    when = timezone.now() - timedelta(days=days_ago)
    Swipe.objects.filter(pk=swipe.pk).update(updated_at=when)
    return swipe


def test_profile_comes_from_likes_and_skips(user, genres):
    swiped(user, "Arrival", "like", [genres[SCI_FI]])
    swiped(user, "Space Comedy", "like", [genres[SCI_FI], genres[COMEDY]])
    swiped(user, "Dumb Comedy", "skip", [genres[COMEDY]])
    swiped(user, "Seen it", "seen", [genres[COMEDY]])
    swiped(user, "No genres", "like", [])
    swiped(make_user("other@example.com"), "Theirs", "skip", [genres[SCI_FI]])

    profile = services.taste_profile_update(user.pk)

    assert profile is not None
    assert profile == user.taste_profile
    # sci-fi: 2 / (2 + 5); comedy: (1 - 0.5) / (2 + 5)
    assert profile.genre_weights == {str(SCI_FI): 0.286, str(COMEDY): 0.071}
    assert profile.swipe_count == 5
    assert str(profile) == f"{user}'s taste"


def test_old_swipes_count_less(user, genres):
    swiped(user, "Arrival", "like", [genres[SCI_FI]], days_ago=90)

    profile = services.taste_profile_update(user.pk)

    assert profile is not None
    assert profile.genre_weights == {str(SCI_FI): 0.091}  # 0.5 / (0.5 + 5)


def test_updating_again_replaces_the_profile(user, genres):
    swipe = swiped(user, "Arrival", "like", [genres[SCI_FI]])
    services.taste_profile_update(user.pk)
    swipe.decision = "seen"
    swipe.save()

    services.taste_profile_update(user.pk)

    profile = TasteProfile.objects.get()
    assert (profile.genre_weights, profile.swipe_count) == ({}, 1)


@pytest.mark.django_db
def test_a_deleted_user_is_ignored():
    assert services.taste_profile_update(999_999) is None
    assert not TasteProfile.objects.exists()


def test_the_cost_does_not_grow_with_swipes(
    user, genres, django_assert_max_num_queries
):
    for i in range(30):
        swiped(user, f"Movie {i}", "like", list(genres.values()))

    # user, swipes, count, then update_or_create
    with django_assert_max_num_queries(9):
        services.taste_profile_update(user.pk)


def test_admin_is_read_only(admin_client, user):
    services.taste_profile_update(user.pk)

    changelist = reverse("admin:recommendations_tasteprofile_changelist")
    detail = reverse("admin:recommendations_tasteprofile_change", args=[user.pk])
    add = reverse("admin:recommendations_tasteprofile_add")
    assert admin_client.get(changelist).status_code == 200
    assert admin_client.get(detail).status_code == 200
    assert admin_client.get(add).status_code == 403


# --- the task ---


@pytest.fixture
def queued(monkeypatch):
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(
        tasks.update_taste_profile,
        "apply_async",
        lambda args, countdown: calls.append((args[0], countdown)),
    )
    return calls


def test_the_task_updates_the_profile(user, genres):
    swiped(user, "Arrival", "like", [genres[SCI_FI]])

    tasks.update_taste_profile(user.pk)

    assert user.taste_profile.swipe_count == 1


def test_a_burst_of_swipes_queues_one_update(
    user, queued, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        for i in range(5):
            swipe_record(user, movie_id=make_movie(f"M{i}").pk, decision="like")
        assert queued == []  # nothing before the commit

    assert queued == [(user.pk, tasks.TASTE_DELAY)]


@pytest.mark.django_db
def test_users_are_queued_separately(queued):
    tasks.queue_taste_update(1)
    tasks.queue_taste_update(2)

    assert [user_id for user_id, _ in queued] == [1, 2]


def test_swipes_after_the_window_queue_another_update(queued):
    tasks.queue_taste_update(1)
    cache.delete("taste:debounce:1")  # what expiry does
    tasks.queue_taste_update(1)

    assert len(queued) == 2


def test_a_swipe_survives_a_broken_queue(
    user, monkeypatch, django_capture_on_commit_callbacks
):
    def down(*args: Any, **kwargs: Any) -> None:
        raise ConnectionError("no broker")

    monkeypatch.setattr(tasks.update_taste_profile, "apply_async", down)

    with django_capture_on_commit_callbacks(execute=True):
        swipe_record(user, movie_id=make_movie("Up").pk, decision="like")

    assert Swipe.objects.count() == 1
