"""Fixtures shared by every app's tests."""

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.users.models import User
from apps.users.tests.factories import make_user


@pytest.fixture(autouse=True)
def clear_cache() -> None:
    # Throttle counters and cached data must not leak between tests.
    cache.clear()


@pytest.fixture
def api_client() -> APIClient:
    return APIClient()


@pytest.fixture
def user(db: None) -> User:
    return make_user(display_name="Ann")
