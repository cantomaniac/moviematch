from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.openapi import error_responses
from apps.recommendations import questionnaire
from apps.recommendations.api.serializers import QuestionnaireSerializer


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
