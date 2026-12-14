"""Production settings.

Security hardening (HTTPS, secure cookies, HSTS) is added on Day 21.
"""

from .base import *

DEBUG = False

# JSON logs by default, so log tools can parse them.
LOG_FORMAT = env("LOG_FORMAT", default="json")
LOGGING = build_logging_config(LOG_FORMAT, LOG_LEVEL)
