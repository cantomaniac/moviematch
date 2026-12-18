"""Shared OpenAPI pieces, so every endpoint documents errors the same way."""

from typing import Any

from drf_spectacular.utils import OpenApiExample, OpenApiResponse
from rest_framework import serializers


class ErrorBodySerializer(serializers.Serializer[Any]):
    code = serializers.CharField(help_text="Stable, machine-readable error code.")
    message = serializers.CharField(help_text="Human-readable explanation.")
    details = serializers.DictField(
        help_text="Field errors for `validation_error`, otherwise empty."
    )
    request_id = serializers.CharField(
        allow_null=True, help_text="Same as the X-Request-ID response header."
    )


class ErrorResponseSerializer(serializers.Serializer[Any]):
    error = ErrorBodySerializer()


_DESCRIPTIONS = {
    400: "Invalid input (`validation_error`); `details` lists field errors.",
    401: "Missing, expired or invalid token (`not_authenticated`).",
    404: "Not found, or not yours (`not_found`).",
    409: "Not allowed in the current state (`conflict`, `invalid_transition`).",
    429: "Rate limit reached (`throttled`); see the Retry-After header.",
}


def error_responses(*status_codes: int) -> dict[int, OpenApiResponse]:
    """`responses` entries for the given error statuses."""
    return {
        code: OpenApiResponse(ErrorResponseSerializer, description=_DESCRIPTIONS[code])
        for code in status_codes
    }


VALIDATION_ERROR_EXAMPLE = OpenApiExample(
    "Validation error",
    status_codes=["400"],
    response_only=True,
    value={
        "error": {
            "code": "validation_error",
            "message": "Invalid input.",
            "details": {"email": ["A user with this email address already exists."]},
            "request_id": "6f1c2d3e4b5a69788796a5b4c3d2e1f0",
        }
    },
)
