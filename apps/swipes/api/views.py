from typing import cast

from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema
from rest_framework import serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.openapi import VALIDATION_ERROR_EXAMPLE, error_responses
from apps.swipes import services
from apps.swipes.api.serializers import SwipeCreateSerializer, SwipeSerializer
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
            "it to your watchlist, and changing that like removes it. Limited to "
            "120 swipes a minute."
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
