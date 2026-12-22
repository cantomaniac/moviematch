from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.catalog.models import Genre, Movie, MovieAvailability, Provider

# TMDB serves images from its CDN in fixed widths; we store only the path.
# https://developer.themoviedb.org/docs/image-basics
IMAGE_BASE_URL = "https://image.tmdb.org/t/p"


def image_url(path: str, width: str) -> str | None:
    return f"{IMAGE_BASE_URL}/{width}{path}" if path else None


class GenreSerializer(serializers.ModelSerializer[Genre]):
    class Meta:
        model = Genre
        fields = ("id", "name")


class ProviderSerializer(serializers.ModelSerializer[Provider]):
    logo_url = serializers.SerializerMethodField()

    class Meta:
        model = Provider
        fields = ("id", "name", "logo_url")

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_logo_url(self, provider: Provider) -> str | None:
        return image_url(provider.logo_path, "w92")


class AvailabilitySerializer(serializers.ModelSerializer[MovieAvailability]):
    provider = ProviderSerializer()

    class Meta:
        model = MovieAvailability
        fields = ("provider", "kind")


class MovieListSerializer(serializers.ModelSerializer[Movie]):
    """A movie card: what a list or a deck needs, nothing more."""

    year = serializers.SerializerMethodField()
    rating = serializers.FloatField(source="vote_average")
    poster_url = serializers.SerializerMethodField()
    genres: serializers.SlugRelatedField[Genre] = serializers.SlugRelatedField(
        slug_field="name", many=True, read_only=True
    )

    class Meta:
        model = Movie
        fields: tuple[str, ...] = (
            "id",
            "title",
            "year",
            "runtime",
            "rating",
            "vote_count",
            "poster_url",
            "genres",
        )

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_year(self, movie: Movie) -> int | None:
        return movie.release_date.year if movie.release_date else None

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_poster_url(self, movie: Movie) -> str | None:
        return image_url(movie.poster_path, "w342")


class MovieCardSerializer(MovieListSerializer):
    """A movie, plus where it streams on the user's own services."""

    available_on = serializers.SerializerMethodField()

    class Meta(MovieListSerializer.Meta):
        fields = (*MovieListSerializer.Meta.fields, "available_on")

    @extend_schema_field(AvailabilitySerializer(many=True))
    def get_available_on(self, movie: Movie) -> list[dict[str, Any]]:
        # `user_streams` is prefetched by the selectors: the user's services only.
        rows = getattr(movie, "user_streams", [])
        return AvailabilitySerializer(rows, many=True).data  # type: ignore[return-value]


class MovieDetailSerializer(MovieListSerializer):
    backdrop_url = serializers.SerializerMethodField()
    country = serializers.SerializerMethodField()
    available_on = serializers.SerializerMethodField()

    class Meta(MovieListSerializer.Meta):
        fields = (
            *MovieListSerializer.Meta.fields,
            "original_title",
            "overview",
            "release_date",
            "original_language",
            "backdrop_url",
            "tmdb_id",
            "country",
            "available_on",
        )

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_backdrop_url(self, movie: Movie) -> str | None:
        return image_url(movie.backdrop_path, "w780")

    @extend_schema_field(
        serializers.CharField(help_text="The country `available_on` is for.")
    )
    def get_country(self, movie: Movie) -> str:
        return str(self.context["country"])

    @extend_schema_field(AvailabilitySerializer(many=True))
    def get_available_on(self, movie: Movie) -> list[dict[str, Any]]:
        # Filled by selectors.movie_detail() for the user's country only.
        rows = getattr(movie, "local_availability", [])
        return AvailabilitySerializer(rows, many=True).data  # type: ignore[return-value]
