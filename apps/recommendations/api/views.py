from typing import Any, cast

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.openapi import VALIDATION_ERROR_EXAMPLE, error_responses
from apps.recommendations import questionnaire, selectors, services
from apps.recommendations.api.serializers import (
    DeckCardsSerializer,
    DeckCreateSerializer,
    DeckSerializer,
    QuestionnaireSerializer,
)
from apps.recommendations.models import DeckRequest
from apps.users.models import User

CARDS_PER_PAGE = 10
MAX_CARDS_PER_PAGE = 30


def _current_user(request: Request) -> User:
    # These views require IsAuthenticated, which rules out AnonymousUser.
    return cast(User, request.user)


class QuestionnaireView(APIView):
    """The options for picking a movie, straight from the code constants."""

    @extend_schema(
        tags=["picking"],
        summary="Get the questionnaire options",
        description=(
            "Moods, eras, runtimes and languages to choose from before asking "
            "for a deck. "
            "Each option's `key` (or `max_runtime`) is what POST /decks/ accepts. "
            "The same options drive the questionnaire page."
        ),
        responses={200: QuestionnaireSerializer, **error_responses(401)},
    )
    def get(self, request: Request) -> Response:
        data = {
            "moods": questionnaire.MOODS,
            "eras": questionnaire.ERAS,
            "runtimes": questionnaire.RUNTIMES,
            "languages": questionnaire.LANGUAGES,
        }
        return Response(QuestionnaireSerializer(data).data)


class CardsQuerySerializer(serializers.Serializer[Any]):
    limit = serializers.IntegerField(
        min_value=1, max_value=MAX_CARDS_PER_PAGE, default=CARDS_PER_PAGE
    )


class DeckListView(APIView):
    """Answer the questionnaire, get a deck."""

    @extend_schema(
        tags=["picking"],
        summary="Create a deck",
        description=(
            "Saves the answers and returns the deck: up to 30 movies picked for "
            "them, best first and varied, each with 2 or 3 reasons. The first "
            f"{CARDS_PER_PAGE} cards come with it; while `remaining` is above 0, "
            "get more from GET /decks/{deck_id}/cards/."
        ),
        request=DeckCreateSerializer,
        responses={201: DeckSerializer, **error_responses(400, 401)},
        examples=[
            OpenApiExample(
                "Cozy, up to 2 hours",
                request_only=True,
                value={
                    "mood": "cozy",
                    "max_runtime": 120,
                    "era": "modern",
                    "min_rating": 6.5,
                    "only_my_services": False,
                },
            ),
            VALIDATION_ERROR_EXAMPLE,
        ],
    )
    def post(self, request: Request) -> Response:
        answers = DeckCreateSerializer(data=request.data)
        answers.is_valid(raise_exception=True)
        try:
            deck = services.deck_create(
                _current_user(request), **answers.validated_data
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                serializers.as_serializer_error(exc)
            ) from exc
        cards = selectors.build_deck(deck)
        page = cards[:CARDS_PER_PAGE]
        data = {
            "id": deck.pk,
            "size": len(cards),
            "cards": page,
            "remaining": len(cards) - len(page),
        }
        return Response(DeckSerializer(data).data, status=status.HTTP_201_CREATED)


class DeckCardsView(APIView):
    """The next cards of one of your decks."""

    @extend_schema(
        tags=["picking"],
        summary="Get the next cards",
        description=(
            "The deck's next unswiped cards, in order: swipe a card and it "
            "drops out. Only the owner can read a deck; anyone else gets 404."
        ),
        parameters=[
            OpenApiParameter(
                "limit",
                int,
                description=f"Cards to return, 1 to {MAX_CARDS_PER_PAGE}.",
                default=CARDS_PER_PAGE,
            )
        ],
        responses={200: DeckCardsSerializer, **error_responses(400, 401, 404)},
    )
    def get(self, request: Request, deck_id: Any) -> Response:
        query = CardsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            deck = selectors.user_deck(_current_user(request), deck_id)
        except DeckRequest.DoesNotExist as exc:
            raise Http404 from exc
        limit = query.validated_data["limit"]
        # The order comes from the cache; swiped cards drop out, and only this
        # page's movies are loaded.
        order = selectors.unswiped(deck.user, selectors.deck_order(deck))
        refs = order[:limit]
        cards = selectors.load_cards(deck.user, refs)
        data = {"cards": cards, "remaining": len(order) - len(refs)}
        return Response(DeckCardsSerializer(data).data)
