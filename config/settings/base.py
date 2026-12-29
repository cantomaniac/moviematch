"""Settings shared by all environments.

Environment-specific behaviour lives in dev.py, test.py and prod.py.
Secrets and deployment-specific values are read from environment variables
(or a local .env file).
"""

from datetime import timedelta
from pathlib import Path

import environ
from celery.schedules import crontab

from apps.core.logging import build_logging_config, configure_structlog

# Repository root: config/settings/base.py -> config/settings -> config -> root
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")


# Security

SECRET_KEY = env("SECRET_KEY")

DEBUG = env.bool("DEBUG", default=False)

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party apps
    "django_celery_beat",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "drf_spectacular_sidecar",  # Swagger UI / ReDoc files served locally, no CDN
    "django_filters",
    # Local apps
    "apps.core",
    "apps.users",
    "apps.catalog",
    "apps.recommendations",
    "apps.swipes",
]

AUTH_USER_MODEL = "users.User"

MIDDLEWARE = [
    # First, so every later log line of the request carries the ID.
    "apps.core.middleware.RequestIDMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# Database
# https://docs.djangoproject.com/en/5.2/ref/settings/#databases

DATABASES = {
    "default": env.db("DATABASE_URL"),
}


# Passwords
# https://docs.djangoproject.com/en/5.2/topics/auth/passwords/

# The first hasher is used for new passwords; the others can still verify
# older hashes, which Django upgrades on the user's next login.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# Internationalization
# https://docs.djangoproject.com/en/5.2/topics/i18n/

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.2/howto/static-files/

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"


# Email
# EMAIL_URL examples: smtp://mailpit:1025 (dev), consolemail:// (print to console)

EMAIL_CONFIG = env.email_url("EMAIL_URL", default="consolemail://")
EMAIL_BACKEND = EMAIL_CONFIG["EMAIL_BACKEND"]
EMAIL_HOST = EMAIL_CONFIG.get("EMAIL_HOST", "localhost")
EMAIL_PORT = EMAIL_CONFIG.get("EMAIL_PORT", 25)
EMAIL_HOST_USER = EMAIL_CONFIG.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = EMAIL_CONFIG.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = EMAIL_CONFIG.get("EMAIL_USE_TLS", False)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="noreply@localhost")


# Django REST Framework
# https://www.django-rest-framework.org/api-guide/settings/

REST_FRAMEWORK = {
    # JWT first: its WWW-Authenticate header makes "not logged in" a 401.
    # Session auth stays so the HTMX pages and Swagger work with a browser login.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    # Every endpoint requires login unless a view opts out explicitly.
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "EXCEPTION_HANDLER": "apps.core.exceptions.api_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
    # Only views that set `throttle_scope` are limited. Counters live in the
    # cache (Redis), so every web process shares them. Anonymous callers are
    # counted per IP address, logged-in users per account.
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.ScopedRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {
        "auth": "10/min",  # register and log in: slows down password guessing
        "swipes": "120/min",  # per user; a fast human swipes ~1 a second
    },
}


# OpenAPI schema and docs (drf-spectacular)
# https://drf-spectacular.readthedocs.io/en/latest/settings.html

SPECTACULAR_SETTINGS = {
    "TITLE": "MovieMatch API",
    "DESCRIPTION": (
        "Pick a movie alone or with your partner.\n\n"
        "**Try it here:** register with `POST /auth/register/`, get tokens with "
        "`POST /auth/token/`, click **Authorize** and paste the `access` token."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,  # hide /api/schema/ from its own docs
    "SCHEMA_PATH_PREFIX": r"/api/v1",  # tags and operation IDs ignore the prefix
    "COMPONENT_SPLIT_REQUEST": True,  # separate request/response models
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "REDOC_DIST": "SIDECAR",
    # Keep the token in Swagger UI after a page reload.
    "SWAGGER_UI_SETTINGS": {"persistAuthorization": True},
    "TAGS": [
        {"name": "auth", "description": "Accounts and JWT tokens."},
        {"name": "profile", "description": "The logged-in user's own data."},
        {
            "name": "catalog",
            "description": (
                "Movies copied from TMDB, with where to watch them. This product "
                "uses the TMDB API but is not endorsed or certified by TMDB. "
                "Streaming availability data provided by JustWatch."
            ),
        },
        {
            "name": "picking",
            "description": "Answer the questionnaire, get a deck, swipe.",
        },
        {"name": "watchlist", "description": "The movies you want to watch."},
    ],
}


# JWT (djangorestframework-simplejwt)
# https://django-rest-framework-simplejwt.readthedocs.io/en/latest/settings.html

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env.int("JWT_ACCESS_MINUTES", 15)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env.int("JWT_REFRESH_DAYS", 7)),
    # Each refresh returns a new refresh token and blacklists the old one,
    # so a stolen refresh token stops working once the real client uses it.
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}


# Redis
# One Redis server, one logical DB per role:
# 0 = Celery broker, 1 = Django cache (Day 6), 2 = Channels layer (Day 17).

REDIS_URL = env("REDIS_URL", default="redis://localhost:6379").rstrip("/")


# Cache
# Shared by all processes: API throttle counters now, cached data from Day 6.

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": f"{REDIS_URL}/1",
        "KEY_PREFIX": "moviematch",
    },
}


# Celery
# https://docs.celeryq.dev/en/stable/userguide/configuration.html

CELERY_BROKER_URL = f"{REDIS_URL}/0"
CELERY_TASK_ACKS_LATE = True  # re-run a task if the worker dies mid-task
CELERY_WORKER_PREFETCH_MULTIPLIER = 1  # take one task at a time
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_TIME_LIMIT = 300  # seconds
CELERY_TASK_DEFAULT_QUEUE = "default"  # TMDB tasks go to the "sync" queue
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
# Keep our LOGGING config in workers instead of Celery's own log format.
CELERY_WORKER_HIJACK_ROOT_LOGGER = False


# TMDB (https://developer.themoviedb.org/docs)
# The API Read Access Token, sent as a Bearer header. Empty is allowed so the
# app and tests run without one; the client refuses to start without it.

TMDB_API_TOKEN = env("TMDB_API_TOKEN", default="")
TMDB_BASE_URL = "https://api.themoviedb.org/3"

# Countries we keep streaming availability for. TMDB lists ~100 per movie;
# storing all of them would multiply the availability table for no use.
SUPPORTED_COUNTRIES = env.list(
    "SUPPORTED_COUNTRIES", default=["PL", "US", "GB", "DE", "UA"]
)
# Used for "where to watch" when a user hasn't set a country in their profile.
DEFAULT_COUNTRY = env("DEFAULT_COUNTRY", default="PL")

# TMDB work runs on its own queue so a long import never delays user-facing tasks.
CELERY_TASK_ROUTES = {"catalog.*": {"queue": "sync"}}

# Periodic tasks (UTC). Beat copies these into django-celery-beat's tables on
# start, so they also show up (and can be paused) in the admin under
# "Periodic tasks". Genres and providers go first, so the nightly sync can
# link to anything new.
CELERY_BEAT_SCHEDULE = {
    "catalog-sync-genres": {
        "task": "catalog.sync_genres",
        "schedule": crontab(minute=0, hour=2, day_of_week="sunday"),
    },
    "catalog-sync-providers": {
        "task": "catalog.sync_providers",
        "schedule": crontab(minute=15, hour=2, day_of_week="sunday"),
    },
    "catalog-sync-changes": {
        "task": "catalog.sync_changes",
        "schedule": crontab(minute=0, hour=3),
    },
    # sync_changes only refreshes movies we have; this one adds new ones.
    "catalog-import-popular": {
        "task": "catalog.import_popular",
        "schedule": crontab(minute=0, hour=4, day_of_week="monday"),
    },
}


# Logging
# console = coloured lines for people; json = one JSON object per line for log tools.

LOG_FORMAT = env("LOG_FORMAT", default="console")
LOG_LEVEL = env("LOG_LEVEL", default="INFO")
LOGGING = build_logging_config(LOG_FORMAT, LOG_LEVEL)
configure_structlog()


# Default primary key field type
# https://docs.djangoproject.com/en/5.2/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
