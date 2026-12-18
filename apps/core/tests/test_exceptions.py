from collections.abc import Callable

import pytest
import structlog
from django.http import Http404
from rest_framework import exceptions
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory

from apps.core.exceptions import DomainError, InvalidTransition, api_exception_handler


@pytest.fixture(autouse=True)
def clean_log_context():
    structlog.contextvars.clear_contextvars()
    yield
    structlog.contextvars.clear_contextvars()


def call_view_raising(exc: Exception) -> Response:
    """Run a public DRF view that raises `exc`, through the real handler."""

    @api_view(["GET"])
    @permission_classes([AllowAny])
    def view(request: Request) -> Response:
        raise exc

    return view(APIRequestFactory().get("/"))


def call_view(view: Callable) -> Response:
    return view(APIRequestFactory().get("/"))


def test_validation_error_lists_field_errors():
    response = call_view_raising(
        exceptions.ValidationError({"email": ["Enter a valid email address."]})
    )

    assert response.status_code == 400
    assert response.data["error"] == {
        "code": "validation_error",
        "message": "Invalid input.",
        "details": {"email": ["Enter a valid email address."]},
        "request_id": None,
    }


def test_validation_error_without_fields_uses_non_field_errors():
    response = call_view_raising(exceptions.ValidationError("Passwords don't match."))

    assert response.data["error"]["details"] == {
        "non_field_errors": ["Passwords don't match."]
    }


def test_missing_login_is_not_authenticated():
    @api_view(["GET"])
    @permission_classes([IsAuthenticated])
    def private_view(request: Request) -> Response:
        return Response({})

    response = call_view(private_view)

    assert response.data["error"]["code"] == "not_authenticated"
    assert response.data["error"]["message"] == (
        "Authentication credentials were not provided."
    )


def test_http404_becomes_not_found():
    response = call_view_raising(Http404("No Movie matches the given query."))

    assert response.status_code == 404
    assert response.data["error"]["code"] == "not_found"


def test_throttled_keeps_retry_after_header():
    response = call_view_raising(exceptions.Throttled(wait=30))

    assert response.status_code == 429
    assert response["Retry-After"] == "30"
    assert response.data["error"]["code"] == "throttled"


def test_other_api_exceptions_use_their_default_code():
    response = call_view_raising(exceptions.PermissionDenied())

    assert response.status_code == 403
    assert response.data["error"]["code"] == "permission_denied"


def test_domain_error_becomes_409_conflict():
    response = call_view_raising(DomainError("Already partnered.", details={"id": 7}))

    assert response.status_code == 409
    assert response.data["error"] == {
        "code": "conflict",
        "message": "Already partnered.",
        "details": {"id": 7},
        "request_id": None,
    }


def test_domain_error_subclass_uses_its_code_and_default_message():
    response = call_view_raising(InvalidTransition())

    assert response.status_code == 409
    assert response.data["error"]["code"] == "invalid_transition"
    assert response.data["error"]["message"] == (
        "This action is not allowed in the current state."
    )


def test_error_includes_request_id_from_log_context():
    structlog.contextvars.bind_contextvars(request_id="abc-123")

    response = call_view_raising(exceptions.NotFound())

    assert response.data["error"]["request_id"] == "abc-123"


def test_unexpected_exceptions_are_left_to_django():
    # A bug should become a logged 500, not a tidy 4xx that hides it.
    assert api_exception_handler(ValueError("boom"), context={}) is None
