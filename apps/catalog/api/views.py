from collections.abc import Sequence
from typing import Any, ClassVar

from django.db.models import QuerySet
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import filters, generics, serializers
from rest_framework.request import Request

from apps.catalog import selectors
from apps.catalog.api.filters import MovieFilter
from apps.catalog.api.serializers import (
    GenreSerializer,
    MovieDetailSerializer,
    MovieListSerializer,
    ProviderSerializer,
)
from apps.catalog.models import Genre, Movie, Provider
from apps.core.openapi import error_responses
from apps.core.pagination import PageNumber


class StableOrderingFilter(filters.OrderingFilter):
    """OrderingFilter with public names and a stable order.

    - `view.ordering_aliases` maps a public name to a column, so the API says
      `rating` like the response does, not the column name `vote_average`.
    - The order always ends with the primary key. Without a unique last
      column, rows with equal values (say, 7.5 rating) can come back in any
      order, so paging could show a movie twice or skip one.
    """

    def get_ordering(
        self, request: Request, queryset: QuerySet[Any], view: Any
    ) -> Sequence[str] | None:
        ordering = super().get_ordering(request, queryset, view)
        if not ordering:
            return ordering
        aliases = getattr(view, "ordering_aliases", {})
        return [
            ("-" if term.startswith("-") else "") + aliases.get(term.lstrip("-"), term)
            for term in ordering
        ]

    def filter_queryset(
        self, request: Request, queryset: QuerySet[Any], view: Any
    ) -> QuerySet[Any]:
        queryset = super().filter_queryset(request, queryset, view)
        ordering = queryset.query.order_by or queryset.model._meta.ordering
        return queryset.order_by(*ordering, "pk")


@extend_schema_view(
    get=extend_schema(
        tags=["catalog"],
        summary="List movies",
        description=(
            "Most popular first. Filters can be combined. Adult titles are never "
            "listed. `ordering` accepts `popularity`, `rating`, `release_date` "
            "and `title`; prefix with `-` for descending, e.g. `-rating`."
        ),
        responses={200: MovieListSerializer(many=True), **error_responses(400, 401)},
    )
)
class MovieListView(generics.ListAPIView[Movie]):
    serializer_class = MovieListSerializer
    pagination_class = PageNumber
    filter_backends = (DjangoFilterBackend, filters.SearchFilter, StableOrderingFilter)
    filterset_class = MovieFilter
    search_fields = ("title", "original_title")
    ordering_fields = ("popularity", "rating", "release_date", "title")
    ordering_aliases: ClassVar[dict[str, str]] = {"rating": "vote_average"}

    def get_queryset(self) -> QuerySet[Movie]:
        return selectors.movie_list()


@extend_schema_view(
    get=extend_schema(
        tags=["catalog"],
        summary="Get a movie",
        description=(
            "Everything about one movie, plus where to watch it in your "
            "profile's country (or the default country if you haven't set one)."
        ),
        responses={200: MovieDetailSerializer, **error_responses(401, 404)},
    )
)
class MovieDetailView(generics.RetrieveAPIView[Movie]):
    serializer_class = MovieDetailSerializer

    def get_queryset(self) -> QuerySet[Movie]:
        return selectors.movie_detail(selectors.user_country(self.request.user))

    def get_serializer_context(self) -> dict[str, Any]:
        country = selectors.user_country(self.request.user)
        return {**super().get_serializer_context(), "country": country}


@extend_schema_view(
    get=extend_schema(
        tags=["catalog"],
        summary="List genres",
        description="All genres, for the `genre` filter of GET /movies/.",
        responses={200: GenreSerializer(many=True), **error_responses(401)},
    )
)
class GenreListView(generics.ListAPIView[Genre]):
    serializer_class = GenreSerializer
    pagination_class = None  # about 20 genres; one response is simpler

    def get_queryset(self) -> QuerySet[Genre]:
        return selectors.genre_list()


class CountryQuerySerializer(serializers.Serializer[Any]):
    country = serializers.RegexField(
        r"^[A-Za-z]{2}$",
        required=False,
        help_text="Two-letter country code. Defaults to your profile's country.",
    )


@extend_schema_view(
    get=extend_schema(
        tags=["catalog"],
        summary="List streaming services in a country",
        description=(
            "Services that stream at least one movie in the catalog in that "
            "country, most important first. Use their IDs for the `provider` "
            "filter of GET /movies/."
        ),
        parameters=[
            OpenApiParameter(
                "country",
                OpenApiTypes.STR,
                description="Two-letter code, e.g. PL. Defaults to your profile's.",
            )
        ],
        responses={200: ProviderSerializer(many=True), **error_responses(400, 401)},
    )
)
class ProviderListView(generics.ListAPIView[Provider]):
    serializer_class = ProviderSerializer
    pagination_class = None  # a few dozen per country

    def get_queryset(self) -> QuerySet[Provider]:
        query = CountryQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        country = query.validated_data.get("country") or selectors.user_country(
            self.request.user
        )
        return selectors.providers_in(country.upper())
