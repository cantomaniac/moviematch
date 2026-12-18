"""Typed TMDB responses.

The client turns TMDB's JSON into these frozen dataclasses, so the rest of the
code never handles raw dicts. Each `from_api` keeps only the fields we use and
normalises TMDB's quirks (empty strings or 0 for "unknown", null image paths).
"""

import datetime
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from apps.catalog.models import AvailabilityKind

type JSON = dict[str, Any]


def _date(value: str | None) -> datetime.date | None:
    # TMDB sends "" for unknown release dates.
    return datetime.date.fromisoformat(value) if value else None


@dataclass(frozen=True, slots=True)
class TMDBGenre:
    id: int
    name: str

    @classmethod
    def from_api(cls, data: JSON) -> "TMDBGenre":
        return cls(id=data["id"], name=data["name"])


@dataclass(frozen=True, slots=True)
class TMDBProvider:
    id: int
    name: str
    logo_path: str
    display_priority: int

    @classmethod
    def from_api(cls, data: JSON, country: str | None = None) -> "TMDBProvider":
        # The provider list has a priority per country; prefer that one.
        priorities: dict[str, int] = data.get("display_priorities") or {}
        priority = priorities.get(country or "", data.get("display_priority"))
        return cls(
            id=data["provider_id"],
            name=data["provider_name"],
            logo_path=data.get("logo_path") or "",
            display_priority=int(priority or 0),
        )


@dataclass(frozen=True, slots=True)
class TMDBAvailability:
    """One way to watch a movie in one country, e.g. Netflix, subscription."""

    provider: TMDBProvider
    kind: AvailabilityKind


@dataclass(frozen=True, slots=True)
class TMDBMovieSummary:
    """A movie as it appears in a discover list: enough to queue a full fetch."""

    id: int
    title: str
    popularity: float

    @classmethod
    def from_api(cls, data: JSON) -> "TMDBMovieSummary":
        return cls(
            id=data["id"],
            title=data["title"],
            popularity=data.get("popularity") or 0.0,
        )


def _availability(data: JSON) -> Mapping[str, tuple[TMDBAvailability, ...]]:
    """Parse `watch/providers` into {country: (availability, ...)}.

    TMDB groups providers by kind ("flatrate", "rent", ...); kinds we don't
    model, and the JustWatch "link", are ignored.
    """
    by_country: dict[str, tuple[TMDBAvailability, ...]] = {}
    for country, kinds in (data.get("results") or {}).items():
        by_country[country] = tuple(
            TMDBAvailability(TMDBProvider.from_api(provider), AvailabilityKind(kind))
            for kind in AvailabilityKind.values
            for provider in kinds.get(kind) or ()
        )
    return by_country


@dataclass(frozen=True, slots=True)
class TMDBMovie:
    """Full movie details, including where it can be watched."""

    id: int
    title: str
    original_title: str
    overview: str
    release_date: datetime.date | None
    runtime: int | None
    original_language: str
    poster_path: str
    backdrop_path: str
    vote_average: float
    vote_count: int
    popularity: float
    adult: bool
    genres: tuple[TMDBGenre, ...]
    availability: Mapping[str, tuple[TMDBAvailability, ...]]

    @classmethod
    def from_api(cls, data: JSON) -> "TMDBMovie":
        return cls(
            id=data["id"],
            title=data["title"],
            original_title=data.get("original_title") or "",
            overview=data.get("overview") or "",
            release_date=_date(data.get("release_date")),
            # 0 means "unknown" on TMDB, not a zero-minute movie.
            runtime=data.get("runtime") or None,
            original_language=data.get("original_language") or "",
            poster_path=data.get("poster_path") or "",
            backdrop_path=data.get("backdrop_path") or "",
            vote_average=data.get("vote_average") or 0.0,
            vote_count=data.get("vote_count") or 0,
            popularity=data.get("popularity") or 0.0,
            adult=bool(data.get("adult")),
            genres=tuple(TMDBGenre.from_api(g) for g in data.get("genres") or ()),
            availability=_availability(data.get("watch/providers") or {}),
        )


@dataclass(frozen=True, slots=True)
class TMDBProviderList:
    """The streaming services TMDB knows for one country."""

    country: str
    providers: tuple[TMDBProvider, ...]

    @classmethod
    def from_api(cls, data: JSON, country: str) -> "TMDBProviderList":
        return cls(
            country=country,
            providers=tuple(TMDBProvider.from_api(p, country) for p in data["results"]),
        )


@dataclass(frozen=True, slots=True)
class TMDBPage[T]:
    """One page of a paginated TMDB list."""

    page: int
    total_pages: int
    total_results: int
    results: tuple[T, ...]

    @classmethod
    def from_api(cls, data: JSON, parse: Callable[[JSON], T]) -> "TMDBPage[T]":
        return cls(
            page=data["page"],
            total_pages=data["total_pages"],
            total_results=data["total_results"],
            results=tuple(parse(item) for item in data["results"]),
        )

    @property
    def has_next(self) -> bool:
        return self.page < self.total_pages
