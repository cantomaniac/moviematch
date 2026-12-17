"""Fixtures shared by every app's tests."""

import pytest
from rest_framework.test import APIClient

from apps.users.models import User
from apps.users.tests.factories import make_user


@pytest.fixture
def api_client() -> APIClient:
    return APIClient()


@pytest.fixture
def user(db: None) -> User:
    return make_user(display_name="Ann")
