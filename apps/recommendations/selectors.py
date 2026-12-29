"""The candidate query: from the whole catalog to the top 300 in SQL
(spec §8.3, step 1).

The database does the heavy part, because it can see every movie at once:
the questionnaire's hard filters, then the base score from engine/scoring.py,
written again as SQL expressions, then ORDER BY score LIMIT 300. The engine
re-ranks those 300 in Python. Tests check that SQL and Python agree.
"""

import math
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from django.db.models import (
    Case,
    Exists,
    F,
    FloatField,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    Sum,
    Value,
    When,
)
from django.db.models.expressions import Combinable
from django.db.models.functions import Cast, Coalesce, Greatest, Least, Ln

from apps.catalog.models import Genre, Movie, MovieAvailability
from apps.catalog.selectors import STREAMABLE_KINDS, mean_rating, user_country
from apps.recommendations import cache as deck_cache
from apps.recommendations.engine import scoring
from apps.recommendations.engine.moods import Mood, get_mood
from apps.recommendations.engine.ranking import Candidate, rerank
from apps.recommendations.engine.reasons import MovieFacts, reasons
from apps.recommendations.models import DeckRequest, TasteProfile
from apps.recommendations.questionnaire import era_years
from apps.swipes.models import Swipe, WatchlistItem
from apps.users.models import User

# Below this many votes a rating says too little, however the Bayesian
# formula softens it (spec §8.3).
MIN_VOTES = 200
CANDIDATE_LIMIT = 300


@dataclass(frozen=True)
class ScoredMovie:
    """A candidate: the movie (genres and `user_streams` prefetched) and its
    base score as the database computed it."""

    movie: Movie
    base: scoring.BaseScore


def candidate_movies(
    deck: DeckRequest,
    *,
    exclude_movie_ids: Iterable[int] = (),
    limit: int = CANDIDATE_LIMIT,
) -> list[ScoredMovie]:
    """The best `limit` movies for these answers, best first.

    Two steps, for speed. Scoring needs a GROUP BY over the genre join, so
    it selects only IDs and numbers: carrying every movie column (overviews
    included) through the aggregate and into Python made it slower than the
    whole step 2. Step 2 then loads the winners by primary key.

    Movies swiped or on the watchlist before the deck was created are left out;
    `exclude_movie_ids` leaves out more. Queries: the user's services, the
    scores, the movies, their genres and their streams (plus the mean rating
    once a day, when its cache is cold).
    """
    user = deck.user
    country = user_country(user)
    service_ids = list(user.streaming_services.values_list("id", flat=True))

    movies = Movie.objects.visible().filter(
        hard_filters(deck, country=country, service_ids=service_ids)
    )
    # Never offer a movie the user had already swiped (US-3.3) or saved to
    # their watchlist when the deck was made. Later changes don't count, so a
    # deck rebuilt after its cache expires is still the same deck.
    movies = movies.exclude(id__in=swiped_before(deck)).exclude(
        id__in=on_watchlist_before(deck)
    )
    excluded = list(exclude_movie_ids)
    if excluded:
        movies = movies.exclude(id__in=excluded)

    # Step 1: score and rank, IDs and numbers only.
    scores = list(
        with_base_score(movies, get_mood(deck.mood), mean_rating())
        .order_by(F("base_score").desc(), "id")
        # F() for annotations: mypy's Django plugin only knows model fields.
        .values_list("id", F("mood_part"), F("quality_part"), F("popularity_part"))[
            :limit
        ]
    )
    if not scores:
        return []

    # Step 2: load the winners, with what the cards and reasons need.
    loaded = load_movies(
        [movie_id for movie_id, *_ in scores], country=country, service_ids=service_ids
    )
    return [
        ScoredMovie(
            movie=loaded[movie_id],
            base=scoring.BaseScore(
                mood=float(mood), quality=float(quality), popularity=float(popularity)
            ),
        )
        for movie_id, mood, quality, popularity in scores
    ]


def swiped_before(deck: DeckRequest) -> QuerySet[Swipe, int]:
    """IDs of movies the user had swiped before this deck was created."""
    return Swipe.objects.filter(
        user_id=deck.user_id, created_at__lt=deck.created_at
    ).values_list("movie_id", flat=True)


def on_watchlist_before(deck: DeckRequest) -> QuerySet[WatchlistItem, int]:
    """IDs of movies on the user's watchlist before this deck was created."""
    return WatchlistItem.objects.filter(
        user_id=deck.user_id, created_at__lt=deck.created_at
    ).values_list("movie_id", flat=True)


def load_movies(
    movie_ids: list[int], *, country: str, service_ids: list[int]
) -> dict[int, Movie]:
    """Movies by ID, with their genres and `user_streams`: where they stream
    on these services in this country (3 queries; 2 with no services)."""
    streams = (
        MovieAvailability.objects.filter(
            country=country, kind__in=STREAMABLE_KINDS, provider_id__in=service_ids
        )
        .select_related("provider")
        .order_by("provider__display_priority", "provider__name")
    )
    movies = Movie.objects.prefetch_related(
        Prefetch("genres", queryset=Genre.objects.only("id", "tmdb_id", "name")),
        Prefetch("availability", queryset=streams, to_attr="user_streams"),
    ).in_bulk(movie_ids)
    return dict(movies.items())  # plain Movie values, for mypy


def hard_filters(deck: DeckRequest, *, country: str, service_ids: list[int]) -> Q:
    """Everything a movie must pass to be considered at all."""
    conditions = Q(vote_count__gte=MIN_VOTES)
    if deck.max_runtime is not None:
        conditions &= Q(runtime__lte=deck.max_runtime)
    year_min, year_max = era_years(deck.era)
    # Date ranges rather than __year, so the release_date index can be used.
    if year_min is not None:
        conditions &= Q(release_date__gte=date(year_min, 1, 1))
    if year_max is not None:
        conditions &= Q(release_date__lt=date(year_max + 1, 1, 1))
    if deck.min_rating is not None:
        conditions &= Q(vote_average__gte=deck.min_rating)
    if deck.language:
        conditions &= Q(original_language=deck.language)
    if deck.only_my_services:
        # With no services saved this matches nothing; the deck endpoint
        # asks the user to pick some first.
        conditions &= Q(
            Exists(
                MovieAvailability.objects.filter(
                    movie=OuterRef("pk"),
                    country=country,
                    kind__in=STREAMABLE_KINDS,
                    provider_id__in=service_ids,
                )
            )
        )
    return conditions


def with_base_score(
    movies: QuerySet[Movie], mood: Mood, mean: float
) -> QuerySet[Movie]:
    """Annotate the base score parts, the same numbers as engine/scoring.py."""
    return movies.annotate(
        mood_fit=_mood_fit(mood),
        mood_part=Case(
            When(
                mood_fit__gt=0, then=Least(F("mood_fit") / scoring.MOOD_FULL_FIT, 1.0)
            ),
            default=Greatest(F("mood_fit"), -1.0),
            output_field=FloatField(),
        ),
        quality_part=Greatest(
            Least(
                (_bayesian_rating(mean) - scoring.RATING_FLOOR)
                / (scoring.RATING_CEILING - scoring.RATING_FLOOR),
                1.0,
            ),
            0.0,
        ),
        popularity_part=Case(
            When(popularity__lte=0, then=Value(0.0)),
            default=Least(
                Ln(F("popularity") + 1.0) / math.log1p(scoring.POPULARITY_CAP), 1.0
            ),
            output_field=FloatField(),
        ),
        base_score=scoring.MOOD_WEIGHT * F("mood_part")
        + scoring.QUALITY_WEIGHT * F("quality_part")
        + scoring.POPULARITY_WEIGHT * F("popularity_part"),
    )


def _mood_fit(mood: Mood) -> Any:
    """Sum of the mood's weights over the movie's genres (a join + SUM)."""
    if not mood.weights:
        return Value(0.0, output_field=FloatField())
    weight = Case(
        *(
            When(genres__tmdb_id=int(genre), then=Value(w))
            for genre, w in mood.weights.items()
        ),
        default=Value(0.0),
        output_field=FloatField(),
    )
    return Coalesce(Sum(weight), 0.0, output_field=FloatField())


def _bayesian_rating(mean: float) -> Combinable:
    """(v / (v + m)) · R + (m / (v + m)) · C, as SQL."""
    votes = Cast("vote_count", FloatField())
    rating = Cast("vote_average", FloatField())
    m = float(scoring.BAYES_MIN_VOTES)
    return votes / (votes + m) * rating + m / (votes + m) * mean


def as_candidate(scored: ScoredMovie) -> Candidate:
    """The engine's view of a movie from candidate_movies()."""
    return Candidate(
        movie_id=scored.movie.pk,
        genre_ids=tuple(genre.tmdb_id for genre in scored.movie.genres.all()),
        base=scored.base,
    )


def facts_for(scored: ScoredMovie) -> MovieFacts:
    """What the reasons quote: rating, votes, and the user's services."""
    movie = scored.movie
    streams = getattr(movie, "user_streams", ())  # set by the prefetch above
    names = dict.fromkeys(stream.provider.name for stream in streams)
    return MovieFacts(
        rating=float(movie.vote_average),
        votes=movie.vote_count,
        providers=tuple(names),
    )


# --- decks ---


@dataclass(frozen=True)
class Card:
    """One card of a deck: the movie (with genres and the user's streams
    prefetched) and why it's there."""

    movie: Movie
    reasons: tuple[str, ...]


def taste_weights(user: User) -> dict[str, float]:
    """The user's genre weights as stored; empty if they have no profile yet."""
    profile = TasteProfile.objects.filter(user=user).only("genre_weights").first()
    return profile.genre_weights if profile else {}


def deck_cards(deck: DeckRequest) -> list[Card]:
    """The whole deck, in order: candidate query, re-ranking, reasons.

    The same deck always comes out the same, as long as the catalog hasn't
    changed: the shuffle is seeded from its ID, and the taste is the copy
    saved on the deck, not the user's current one.
    """
    # JSON object keys are strings; the engine uses TMDB's integer IDs.
    genre_weights = {int(g): weight for g, weight in deck.genre_weights.items()}
    found = {s.movie.pk: s for s in candidate_movies(deck)}
    ranked = rerank(
        [as_candidate(s) for s in found.values()],
        deck_id=deck.pk,
        genre_weights=genre_weights,
    )
    mood = get_mood(deck.mood)
    names = {
        genre.tmdb_id: genre.name
        for scored in found.values()
        for genre in scored.movie.genres.all()
    }
    return [
        Card(
            movie=found[movie.movie_id].movie,
            reasons=tuple(
                reasons(
                    movie,
                    mood=mood,
                    facts=facts_for(found[movie.movie_id]),
                    genre_weights=genre_weights,
                    genre_names=names,
                )
            ),
        )
        for movie in ranked
    ]


def user_deck(user: User, deck_id: uuid.UUID) -> DeckRequest:
    """The user's own deck. Anyone else's raises DoesNotExist, so a view
    answers 404 either way and deck IDs can't be probed (spec BR-4)."""
    return DeckRequest.objects.select_related("user").get(pk=deck_id, user=user)


def build_deck(deck: DeckRequest) -> list[Card]:
    """Build the whole deck and cache its order and reasons (POST /decks/)."""
    cards = deck_cards(deck)
    deck_cache.remember_deck(deck.pk, [(c.movie.pk, c.reasons) for c in cards])
    return cards


def deck_order(deck: DeckRequest) -> list[deck_cache.CardRef]:
    """The deck's order and reasons: from the cache, or rebuilt if it expired."""
    order = deck_cache.cached_deck(deck.pk)
    if order is None:
        order = [(c.movie.pk, c.reasons) for c in build_deck(deck)]
    return order


def load_cards(user: User, refs: Sequence[deck_cache.CardRef]) -> list[Card]:
    """Cards for these cached entries, in order (GET /cards/).

    Loads only these movies: 4 queries for any page (3 with no services).
    A movie removed from the catalog since the deck was built is skipped.
    """
    service_ids = list(user.streaming_services.values_list("id", flat=True))
    movies = load_movies(
        [movie_id for movie_id, _ in refs],
        country=user_country(user),
        service_ids=service_ids,
    )
    return [
        Card(movie=movies[movie_id], reasons=reasons)
        for movie_id, reasons in refs
        if movie_id in movies
    ]


def unswiped(
    user: User, order: Sequence[deck_cache.CardRef]
) -> list[deck_cache.CardRef]:
    """The deck's cards the user hasn't swiped yet, still in order (1 query)."""
    swiped = set(
        Swipe.objects.filter(
            user=user, movie_id__in=[movie_id for movie_id, _ in order]
        ).values_list("movie_id", flat=True)
    )
    return [ref for ref in order if ref[0] not in swiped]
