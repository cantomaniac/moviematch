"""Movies, genres and streaming availability, copied from TMDB.

TMDB is the source of truth: these tables are a local copy kept fresh by the
sync tasks, so every row carries TMDB's own ID (`tmdb_id`) for upserts.
"""

from datetime import timedelta
from decimal import Decimal
from typing import ClassVar

from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedModel


class Genre(TimeStampedModel):
    tmdb_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=50)

    class Meta:
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name


class Provider(TimeStampedModel):
    """A streaming service, such as Netflix."""

    tmdb_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=100)
    logo_path = models.CharField(max_length=255, blank=True)
    # TMDB's suggested order for showing providers (lower comes first).
    display_priority = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_priority", "name")

    def __str__(self) -> str:
        return self.name


class MovieQuerySet(models.QuerySet["Movie"]):
    def visible(self) -> "MovieQuerySet":
        """Movies we show to users: adult titles are always left out."""
        return self.filter(adult=False)


class Movie(TimeStampedModel):
    tmdb_id = models.PositiveIntegerField(unique=True)
    title = models.CharField(max_length=255)
    original_title = models.CharField(max_length=255, blank=True)
    overview = models.TextField(blank=True)
    release_date = models.DateField(null=True, blank=True, db_index=True)
    runtime = models.PositiveSmallIntegerField(
        null=True, blank=True, db_index=True, help_text="Minutes."
    )
    original_language = models.CharField(max_length=8, blank=True)
    # Paths on TMDB's image CDN, e.g. "/abc.jpg"; no files are stored here.
    poster_path = models.CharField(max_length=255, blank=True)
    backdrop_path = models.CharField(max_length=255, blank=True)
    vote_average = models.DecimalField(
        max_digits=3, decimal_places=1, default=Decimal("0.0")
    )
    vote_count = models.PositiveIntegerField(default=0)
    popularity = models.FloatField(default=0.0)
    adult = models.BooleanField(default=False)
    genres = models.ManyToManyField(Genre, related_name="movies", blank=True)
    tmdb_synced_at = models.DateTimeField(default=timezone.now)

    objects = MovieQuerySet.as_manager()

    class Meta:
        ordering = ("-popularity",)
        indexes: ClassVar[list[models.Index]] = [
            # Also serves filters on vote_count alone (leftmost column).
            models.Index(
                fields=["vote_count", "vote_average"], name="catalog_movie_votes_idx"
            ),
            models.Index(fields=["-popularity"], name="catalog_movie_popularity_idx"),
        ]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(vote_average__gte=0, vote_average__lte=10),
                name="catalog_movie_vote_average_0_10",
                violation_error_message="vote_average must be between 0 and 10.",
            ),
        ]

    def __str__(self) -> str:
        if self.release_date:
            return f"{self.title} ({self.release_date.year})"
        return self.title


class AvailabilityKind(models.TextChoices):
    FLATRATE = "flatrate", "Subscription"
    FREE = "free", "Free"
    ADS = "ads", "Free with ads"
    RENT = "rent", "Rent"
    BUY = "buy", "Buy"


class MovieAvailability(TimeStampedModel):
    """Where a movie can be watched in one country, and how."""

    Kind = AvailabilityKind  # so callers can write MovieAvailability.Kind.RENT

    movie = models.ForeignKey(
        Movie, on_delete=models.CASCADE, related_name="availability"
    )
    provider = models.ForeignKey(
        Provider, on_delete=models.CASCADE, related_name="availability"
    )
    country = models.CharField(max_length=2, help_text="ISO 3166-1 alpha-2, e.g. PL.")
    kind = models.CharField(max_length=10, choices=AvailabilityKind)

    class Meta:
        verbose_name_plural = "movie availability"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["movie", "provider", "country", "kind"],
                name="catalog_availability_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(country__regex=r"^[A-Z]{2}$"),
                name="catalog_availability_country_iso2",
                violation_error_message="Country must be a two-letter upper-case code.",
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=AvailabilityKind.values),
                name="catalog_availability_kind_valid",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            # "Movies on my services in my country": the deck's main filter.
            models.Index(
                fields=["country", "provider", "kind"],
                name="catalog_availability_cpk_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.movie} on {self.provider} ({self.country}, {self.kind})"


class SyncKind(models.TextChoices):
    GENRES = "genres", "Genres"
    INITIAL = "initial", "Initial import"
    CHANGES = "changes", "Changes"
    PROVIDERS = "providers", "Providers"
    POPULAR = "popular", "Popular movies"


class SyncStatus(models.TextChoices):
    RUNNING = "running", "Running"
    SUCCESS = "success", "Success"
    FAILED = "failed", "Failed"


class SyncRun(models.Model):
    """One TMDB import or refresh, kept as history for admins.

    `sync_changes` also reads it: the newest successful `changes` run marks
    where the next run's window starts.
    """

    Kind = SyncKind
    Status = SyncStatus

    kind = models.CharField(max_length=10, choices=SyncKind)
    status = models.CharField(
        max_length=10, choices=SyncStatus, default=SyncStatus.RUNNING
    )
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    # Counts such as {"created": 12, "updated": 340, "failed": 1}.
    stats = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ("-started_at",)
        get_latest_by = "started_at"
        indexes: ClassVar[list[models.Index]] = [
            # "Latest successful run of this kind".
            models.Index(
                fields=["kind", "status", "-started_at"],
                name="catalog_syncrun_latest_idx",
            ),
        ]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(kind__in=SyncKind.values),
                name="catalog_syncrun_kind_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=SyncStatus.values),
                name="catalog_syncrun_status_valid",
            ),
            # Running runs have no finish time; finished ones have one, and it
            # can't be before the start. The explicit isnull=False matters: in
            # SQL `NULL >= x` is NULL, and a CHECK that gives NULL passes.
            models.CheckConstraint(
                condition=(
                    models.Q(status=SyncStatus.RUNNING, finished_at__isnull=True)
                    | (
                        ~models.Q(status=SyncStatus.RUNNING)
                        & models.Q(
                            finished_at__isnull=False,
                            finished_at__gte=models.F("started_at"),
                        )
                    )
                ),
                name="catalog_syncrun_finished_matches_status",
                violation_error_message=(
                    "finished_at must be empty while running and set (not before "
                    "started_at) once finished."
                ),
            ),
        ]

    def __str__(self) -> str:
        started = f"{self.started_at:%Y-%m-%d %H:%M}"
        return f"{self.get_kind_display()} sync, {started} ({self.status})"

    @property
    def duration(self) -> timedelta | None:
        if self.finished_at is None:
            return None
        return self.finished_at - self.started_at
