"""API errors: domain exceptions and the DRF exception handler.

Every API error has the same shape, so clients need one parser:

    {"error": {"code": "...", "message": "...", "details": {...}, "request_id": "..."}}

`code` is stable and meant for code; `message` is for people; `details`
holds field errors for validation failures; `request_id` matches the
X-Request-ID header and the server's log lines.
"""

from typing import Any

import structlog
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler


class DomainError(Exception):
    """A business rule was violated (raised by services, not views).

    Subclasses set `code`; views don't need to catch these, the handler turns
    them into a 409 response.
    """

    status_code = status.HTTP_409_CONFLICT
    code = "conflict"
    default_message = "The request conflicts with the current state."

    def __init__(
        self, message: str | None = None, *, details: dict[str, Any] | None = None
    ) -> None:
        self.message = message or self.default_message
        self.details = details or {}
        super().__init__(self.message)


class InvalidTransition(DomainError):
    """A state machine was asked for a move it doesn't allow."""

    code = "invalid_transition"
    default_message = "This action is not allowed in the current state."


def error_body(
    code: str, message: str, details: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
            "request_id": structlog.contextvars.get_contextvars().get("request_id"),
        }
    }


def api_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    if isinstance(exc, DomainError):
        return Response(
            error_body(exc.code, exc.message, exc.details), status=exc.status_code
        )

    # DRF's handler sets the status and headers (WWW-Authenticate,
    # Retry-After) and turns Http404/PermissionDenied into API exceptions.
    response = exception_handler(exc, context)
    if response is None:
        # Not an API error (a bug): let Django return 500 and log it.
        return None

    if isinstance(exc, exceptions.ValidationError):
        data = response.data
        details = data if isinstance(data, dict) else {"non_field_errors": data}
        response.data = error_body("validation_error", "Invalid input.", details)
        return response

    response.data = error_body(_error_code(exc), _error_message(response.data))
    return response


def _error_code(exc: Exception) -> str:
    if isinstance(exc, Http404):
        return "not_found"
    # One code for "who are you?" problems: missing, expired or invalid token.
    if isinstance(exc, exceptions.NotAuthenticated | exceptions.AuthenticationFailed):
        return "not_authenticated"
    if isinstance(exc, exceptions.APIException):
        return str(exc.default_code)
    return "error"


def _error_message(data: Any) -> str:
    if isinstance(data, dict) and "detail" in data:
        return str(data["detail"])
    return "Request failed."
