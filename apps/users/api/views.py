from typing import cast

from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.core.openapi import VALIDATION_ERROR_EXAMPLE, error_responses
from apps.users import selectors, services
from apps.users.api.serializers import (
    LogoutSerializer,
    ProfileUpdateSerializer,
    RegisterSerializer,
    StreamingServicesSerializer,
    StreamingServicesUpdateSerializer,
    UserSerializer,
)
from apps.users.models import User


def _current_user(request: Request) -> User:
    # Views using this require IsAuthenticated, which rules out AnonymousUser.
    return cast(User, request.user)


class RegisterView(APIView):
    """Create an account. Log in afterwards with /auth/token/."""

    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_scope = "auth"

    @extend_schema(
        tags=["auth"],
        summary="Register",
        description=(
            "Creates an account. The email is stored lowercase and the country "
            "uppercase. Limited to 10 requests per minute per IP address."
        ),
        request=RegisterSerializer,
        responses={201: UserSerializer, **error_responses(400, 429)},
        examples=[
            OpenApiExample(
                "New account",
                request_only=True,
                value={
                    "email": "ann@example.com",
                    "password": "S3cure-pass-phrase",
                    "display_name": "Ann",
                    "country": "PL",
                },
            ),
            VALIDATION_ERROR_EXAMPLE,
        ],
    )
    def post(self, request: Request) -> Response:
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = services.register_user(**serializer.validated_data)
        except DjangoValidationError as exc:
            # Same 400 format as serializer errors.
            raise serializers.ValidationError(
                serializers.as_serializer_error(exc)
            ) from exc
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


class MeView(APIView):
    """The logged-in user's own profile.

    There's no user ID in the URL, so nobody can ask for someone else's.
    Only GET and PATCH are defined, so DRF answers anything else with 405.
    """

    @extend_schema(
        tags=["profile"],
        summary="Get my profile",
        responses={200: UserSerializer, **error_responses(401)},
    )
    def get(self, request: Request) -> Response:
        return Response(UserSerializer(_current_user(request)).data)

    @extend_schema(
        tags=["profile"],
        summary="Update my profile",
        description="Send only the fields to change. The email can't be changed.",
        request=ProfileUpdateSerializer,
        responses={200: UserSerializer, **error_responses(400, 401)},
    )
    def patch(self, request: Request) -> Response:
        serializer = ProfileUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = _current_user(request)
        try:
            services.update_profile(user, **serializer.validated_data)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                serializers.as_serializer_error(exc)
            ) from exc
        return Response(UserSerializer(user).data)


class MyServicesView(APIView):
    """The streaming services the logged-in user can watch on."""

    @extend_schema(
        tags=["profile"],
        summary="Get my streaming services",
        responses={200: StreamingServicesSerializer, **error_responses(401)},
    )
    def get(self, request: Request) -> Response:
        providers = selectors.streaming_services(_current_user(request))
        return Response(StreamingServicesSerializer({"providers": providers}).data)

    @extend_schema(
        tags=["profile"],
        summary="Replace my streaming services",
        description=(
            "Send the **whole** list: services you leave out are removed, and "
            "`[]` clears it. Duplicates are ignored. Get IDs from GET /providers/."
        ),
        request=StreamingServicesUpdateSerializer,
        responses={200: StreamingServicesSerializer, **error_responses(400, 401)},
        examples=[
            OpenApiExample(
                "Netflix and Disney Plus",
                request_only=True,
                value={"provider_ids": [1, 16]},
            ),
            VALIDATION_ERROR_EXAMPLE,
        ],
    )
    def put(self, request: Request) -> Response:
        serializer = StreamingServicesUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            providers = services.set_streaming_services(
                _current_user(request), serializer.validated_data["provider_ids"]
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                serializers.as_serializer_error(exc)
            ) from exc
        return Response(StreamingServicesSerializer({"providers": providers}).data)


@extend_schema(
    tags=["auth"],
    summary="Log in (get tokens)",
    description=(
        "Returns a 15-minute `access` token and a 7-day `refresh` token. Send "
        "the access token as `Authorization: Bearer <access>`. Limited to 10 "
        "requests per minute per IP address."
    ),
    responses={200: TokenObtainPairView.serializer_class, **error_responses(401, 429)},
)
class TokenView(TokenObtainPairView):
    throttle_scope = "auth"


@extend_schema(
    tags=["auth"],
    summary="Refresh tokens",
    description=(
        "Returns a new access token **and a new refresh token**. The refresh "
        "token you sent is blacklisted, so keep only the new one."
    ),
    responses={200: TokenRefreshView.serializer_class, **error_responses(401)},
)
class RefreshView(TokenRefreshView):
    pass


class LogoutView(APIView):
    """Blacklist a refresh token so it can't create new access tokens."""

    @extend_schema(
        tags=["auth"],
        summary="Log out",
        description=(
            "Blacklists your refresh token. The access token keeps working until "
            "it expires (15 minutes at most), so clients should delete both."
        ),
        request=LogoutSerializer,
        responses={204: None, **error_responses(400, 401)},
    )
    def post(self, request: Request) -> Response:
        serializer = LogoutSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.validated_data["refresh"].blacklist()
        return Response(status=status.HTTP_204_NO_CONTENT)
