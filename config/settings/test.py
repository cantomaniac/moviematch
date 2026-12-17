"""Settings for the test suite."""

from .base import *

# Argon2 is deliberately slow; a fast hasher keeps tests that create users quick.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# In-process cache: tests don't share throttle counters with a running dev
# server, and conftest.py clears it before every test.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
