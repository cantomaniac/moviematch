from typing import cast

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import QuerySet
from django.http import Http404
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_view,
)
from rest_framework import generics, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.openapi import VALIDATION_ERROR_EXAMPLE, error_responses
from apps.core.pagination import NewestFirst
from apps.swipes import selectors, services
from apps.swipes.api.filters import WatchlistFilter
from apps.swipes.api.serializers import (
    SwipeCreateSerializer,
    SwipeSerializer,
    WatchlistAddSerializer,
    WatchlistItemSerializer,
    WatchlistUpdateSerializer,
)
from apps.swipes.models import WatchlistItem, WatchlistSource
from apps.users.models import User


class SwipeListView(APIView):
    """Record a swipe on a card."""

    throttle_scope = "swipes"

    @extend_schema(
        tags=["picking"],
        summary="Swipe a movie",
        description=(
            "Like, skip or mark as seen. Swiping the same movie again changes "
            "the decision instead of adding a second swipe: `201` the first "
            "time, `200` after that. A swiped movie leaves its deck's "
            "remaining cards and never comes back in your decks. A like adds "
            "it to your watchlist, and changing that like removes it. `seen` "
            "marks a movie you matched on or added by hand as watched. Limited "
            "to 120 swipes a minute."
        ),
        request=SwipeCreateSerializer,
        responses={
            201: OpenApiResponse(SwipeSerializer, description="First swipe."),
            200: OpenApiResponse(SwipeSerializer, description="Decision changed."),
            **error_responses(400, 401, 429),
        },
        examples=[
            OpenApiExample(
                "Like",
                request_only=True,
                value={
                    "movie_id": 512,
                    "decision": "like",
                    "deck_id": "<id from POST /decks/>",
                },
            ),
            VALIDATION_ERROR_EXAMPLE,
        ],
    )
    def post(self, request: Request) -> Response:
        data = SwipeCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            result = services.swipe_record(
                cast(User, request.user), **data.validated_data
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                serializers.as_serializer_error(exc)
            ) from exc
        return Response(
            SwipeSerializer(result).data,
            status=status.HTTP_201_CREATED if result.created else status.HTTP_200_OK,
        )


@extend_schema_view(
    get=extend_schema(
        tags=["watchlist"],
        summary="List your watchlist",
        description=(
            "Newest first. `source` says how the movie got here; `watched_at` "
            "is null until it's marked as watched; `available_on` lists the "
            "ones of your services it streams on now. Follow `next` for more; a "
            "cursor keeps its place even if movies are added or removed while "
            "you scroll. A broken cursor is a 404. Filters can be combined, "
            "and `genre` and `source` take a list: `?genre=1,2` finds movies "
            "with either."
        ),
        # explode=False: one comma-separated value, not a repeated name.
        parameters=[
            OpenApiParameter(
                "genre",
                int,
                many=True,
                explode=False,
                style="form",
                description="Genre IDs from GET /genres/, e.g. `1,2`.",
            ),
            OpenApiParameter(
                "source",
                str,
                many=True,
                explode=False,
                style="form",
                enum=WatchlistSource.values,
                description="How the movie got on the list, e.g. `solo,match`.",
            ),
        ],
        responses={
            200: WatchlistItemSerializer(many=True),
            **error_responses(400, 401, 404),
        },
    )
)
class WatchlistView(generics.ListAPIView[WatchlistItem]):
    """The user's own watchlist: read it, or add a movie by hand."""

    queryset = WatchlistItem.objects.none()  # only tells Swagger the model
    serializer_class = WatchlistItemSerializer
    pagination_class = NewestFirst
    filter_backends = (DjangoFilterBackend,)
    filterset_class = WatchlistFilter

    def get_queryset(self) -> QuerySet[WatchlistItem]:
        return selectors.watchlist(cast(User, self.request.user))

    @extend_schema(
        tags=["watchlist"],
        summary="Add a movie",
        description=(
            "Adds a movie by hand (`source` is `manual`), without swiping it. "
            "`201` when it's added; `200` if it was already on the list, which "
            "changes nothing. Unlike a liked movie, it stays if you later skip "
            "it in a deck."
        ),
        request=WatchlistAddSerializer,
        responses={
            201: OpenApiResponse(WatchlistItemSerializer, description="Added."),
            200: OpenApiResponse(WatchlistItemSerializer, description="Already there."),
            **error_responses(400, 401),
        },
        examples=[VALIDATION_ERROR_EXAMPLE],
    )
    def post(self, request: Request) -> Response:
        data = WatchlistAddSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        user = cast(User, request.user)
        try:
            item, created = services.watchlist_add(user, **data.validated_data)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                serializers.as_serializer_error(exc)
            ) from exc
        return Response(
            WatchlistItemSerializer(selectors.with_card_data(user, item)).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class WatchlistItemView(APIView):
    """One movie on the user's watchlist, by movie ID."""

    @extend_schema(
        tags=["watchlist"],
        summary="Mark as watched",
        description=(
            "`true` sets `watched_at` to now; marking a movie again keeps the "
            "first date. `false` clears it. A watched movie stays on the list."
        ),
        request=WatchlistUpdateSerializer,
        responses={200: WatchlistItemSerializer, **error_responses(400, 401, 404)},
    )
    def patch(self, request: Request, movie_id: int) -> Response:
        data = WatchlistUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        user = cast(User, request.user)
        try:
            item = services.watchlist_set_watched(
                user, movie_id=movie_id, **data.validated_data
            )
        except WatchlistItem.DoesNotExist as exc:
            raise Http404 from exc
        return Response(
            WatchlistItemSerializer(selectors.with_card_data(user, item)).data
        )

    @extend_schema(
        tags=["watchlist"],
        summary="Remove a movie",
        description=(
            "Your swipe stays, so a movie you liked still shapes your taste. A "
            "movie you marked as watched won't come back in your decks."
        ),
        responses={
            204: OpenApiResponse(description="Removed."),
            **error_responses(401, 404),
        },
    )
    def delete(self, request: Request, movie_id: int) -> Response:
        if not services.watchlist_remove(cast(User, request.user), movie_id=movie_id):
            raise Http404
        return Response(status=status.HTTP_204_NO_CONTENT)
