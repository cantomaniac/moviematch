from typing import Any

from rest_framework import serializers
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from apps.catalog.api.serializers import ProviderSerializer
from apps.users.models import User


class UserSerializer(serializers.ModelSerializer[User]):
    class Meta:
        model = User
        fields = ("id", "email", "display_name", "country")
        read_only_fields = fields


class ProfileUpdateSerializer(serializers.Serializer[Any]):
    """Fields a user may change on /me/. Email is not one of them."""

    display_name = serializers.CharField(max_length=50, allow_blank=True)
    country = serializers.CharField(max_length=2, allow_blank=True)


class StreamingServicesUpdateSerializer(serializers.Serializer[Any]):
    """The full set of services; shape checks only (IDs are checked by the service)."""

    provider_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=True,
        help_text="Provider IDs from GET /providers/. Send [] to clear the list.",
    )


class StreamingServicesSerializer(serializers.Serializer[Any]):
    providers = ProviderSerializer(many=True)


class RegisterSerializer(serializers.Serializer[Any]):
    """Shape and format checks only; business rules live in register_user()."""

    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    display_name = serializers.CharField(max_length=50, required=False, default="")
    country = serializers.CharField(max_length=2, required=False, default="")


class LogoutSerializer(serializers.Serializer[Any]):
    refresh = serializers.CharField()

    def validate_refresh(self, value: str) -> RefreshToken:
        try:
            token = RefreshToken(value)  # type: ignore[arg-type]
        except TokenError as exc:
            raise serializers.ValidationError("Token is invalid or expired.") from exc

        # Only your own session can be ended with your access token.
        user = self.context["request"].user
        if str(token.get("user_id")) != str(user.pk):
            raise serializers.ValidationError("Token is invalid or expired.")
        return token
