"""The questionnaire's options, as code constants (spec §6.6 and §7.2).

GET /questionnaire/, the DeckRequest model and the HTMX form all read these,
so the choices shown are always the choices accepted. Moods live in
engine/moods.py because the scoring needs their genre weights too.
"""

from dataclasses import dataclass

from django.db import models

from apps.recommendations.engine.moods import MOODS, Mood

__all__ = [
    "ERAS",
    "LANGUAGES",
    "MOODS",
    "RUNTIMES",
    "Era",
    "EraOption",
    "LanguageOption",
    "Mood",
    "RuntimeOption",
]


class Era(models.TextChoices):
    """When the movie came out. Stored in DeckRequest.era."""

    ANY = "any", "Any time"
    CLASSIC = "classic", "Classics (before 1980)"
    RETRO = "retro", "1980s and 90s"
    MODERN = "modern", "2000 to 2015"
    RECENT = "recent", "Recent (2016 on)"


@dataclass(frozen=True)
class EraOption:
    era: Era
    year_min: int | None  # inclusive; None means no limit
    year_max: int | None

    @property
    def key(self) -> str:
        return self.era.value

    @property
    def label(self) -> str:
        return str(self.era.label)


# Year ranges from spec §6.6. They meet without gaps or overlaps (tested).
ERAS: tuple[EraOption, ...] = (
    EraOption(Era.ANY, None, None),
    EraOption(Era.CLASSIC, None, 1979),
    EraOption(Era.RETRO, 1980, 1999),
    EraOption(Era.MODERN, 2000, 2015),
    EraOption(Era.RECENT, 2016, None),
)


@dataclass(frozen=True)
class RuntimeOption:
    max_runtime: int | None  # minutes; None means no limit
    label: str


# "How much time do you have?" The deck keeps movies up to this length.
RUNTIMES: tuple[RuntimeOption, ...] = (
    RuntimeOption(90, "Up to 1.5 hours"),
    RuntimeOption(120, "Up to 2 hours"),
    RuntimeOption(150, "Up to 2.5 hours"),
    RuntimeOption(None, "No limit"),
)


@dataclass(frozen=True)
class LanguageOption:
    key: str  # TMDB's code for the original language; "" means any
    label: str


# Only languages with enough well-voted movies in the catalog to fill a good
# part of a deck. TMDB writes Cantonese as "cn", which isn't an ISO code.
LANGUAGES: tuple[LanguageOption, ...] = (
    LanguageOption("", "Any language"),
    LanguageOption("en", "English"),
    LanguageOption("ja", "Japanese"),
    LanguageOption("fr", "French"),
    LanguageOption("ko", "Korean"),
    LanguageOption("es", "Spanish"),
    LanguageOption("cn", "Cantonese"),
    LanguageOption("zh", "Mandarin"),
    LanguageOption("it", "Italian"),
    LanguageOption("de", "German"),
)


def era_years(era: str) -> tuple[int | None, int | None]:
    """(year_min, year_max) for an era key. Raises KeyError if unknown."""
    option = {option.key: option for option in ERAS}[era]
    return option.year_min, option.year_max
