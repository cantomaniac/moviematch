"""Settings for the test suite."""

from .base import *  # noqa: F403

# Argon2 is deliberately slow; a fast hasher keeps tests that create users quick.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
