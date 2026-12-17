"""Helpers for creating users in tests."""

from typing import Any

from apps.users.models import User

# Passes every password validator, so tests don't fail for the wrong reason.
TEST_PASSWORD = "S3cure-pass-phrase"


def make_user(email: str = "ann@example.com", **extra: Any) -> User:
    return User.objects.create_user(email=email, password=TEST_PASSWORD, **extra)
