from typing import cast

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView

from apps.users import services
from apps.users.api.serializers import (
    LogoutSerializer,
    ProfileUpdateSerializer,
    RegisterSerializer,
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

    def get(self, request: Request) -> Response:
        return Response(UserSerializer(_current_user(request)).data)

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


class TokenView(TokenObtainPairView):
    """Log in with email + password; returns an access and a refresh token."""

    throttle_scope = "auth"


class LogoutView(APIView):
    """Blacklist a refresh token so it can't create new access tokens.

    The current access token keeps working until it expires (15 minutes at
    most); clients should delete both tokens.
    """

    def post(self, request: Request) -> Response:
        serializer = LogoutSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.validated_data["refresh"].blacklist()
        return Response(status=status.HTTP_204_NO_CONTENT)
