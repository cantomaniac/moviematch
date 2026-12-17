"""Helpers for creating catalog rows in tests."""

import itertools
from typing import Any

from apps.catalog.models import Genre, Movie, MovieAvailability, Provider

_ids = itertools.count(1)


def make_genre(name: str = "Drama", **extra: Any) -> Genre:
    extra.setdefault("tmdb_id", next(_ids))
    return Genre.objects.create(name=name, **extra)


def make_provider(name: str = "Netflix", **extra: Any) -> Provider:
    extra.setdefault("tmdb_id", next(_ids))
    return Provider.objects.create(name=name, **extra)


def make_movie(title: str = "About Time", **extra: Any) -> Movie:
    extra.setdefault("tmdb_id", next(_ids))
    return Movie.objects.create(title=title, **extra)


def make_availability(
    movie: Movie,
    provider: Provider,
    country: str = "PL",
    kind: str = MovieAvailability.Kind.FLATRATE,
) -> MovieAvailability:
    return MovieAvailability.objects.create(
        movie=movie, provider=provider, country=country, kind=kind
    )
