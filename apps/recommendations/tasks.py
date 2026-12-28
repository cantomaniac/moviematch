"""Celery tasks for recommendations. They run on the "default" queue."""

from celery import shared_task
from django.core.cache import cache

from apps.recommendations import services

# Swiping comes in bursts, so one update covers all swipes in this window.
TASTE_DELAY = 10  # seconds


@shared_task(name="recommendations.update_taste_profile")
def update_taste_profile(user_id: int) -> None:
    services.taste_profile_update(user_id)


def queue_taste_update(user_id: int) -> None:
    """Update this user's taste profile in TASTE_DELAY seconds.

    The first swipe sets a flag and schedules the task; until the flag expires
    further swipes add nothing. The task runs at the end of the window, not
    the start, so it sees every swipe made during it: none is left out.
    """
    if cache.add(f"taste:debounce:{user_id}", 1, TASTE_DELAY):
        update_taste_profile.apply_async((user_id,), countdown=TASTE_DELAY)
