"""Errors raised by the TMDB client. Callers only ever need to catch TMDBError."""


class TMDBError(Exception):
    """Any failure talking to TMDB."""


class TMDBAuthError(TMDBError):
    """TMDB rejected the token (401). Retrying won't help; fix TMDB_API_TOKEN."""


class TMDBNotFound(TMDBError):
    """The requested resource doesn't exist on TMDB (404), e.g. a deleted movie."""


class TMDBUnavailable(TMDBError):
    """TMDB kept failing (network errors, 429 or 5xx) after every retry."""


class TMDBResponseError(TMDBError):
    """TMDB answered, but with something we can't parse."""
