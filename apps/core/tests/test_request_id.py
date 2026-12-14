import json
import logging
from types import SimpleNamespace
from typing import cast

import pytest
import structlog
from celery import Task
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory

from apps.core.celery_signals import add_request_id_to_headers, bind_task_context
from apps.core.logging import build_logging_config
from apps.core.middleware import REQUEST_ID_HEADER, RequestIDMiddleware


@pytest.fixture(autouse=True)
def clean_log_context():
    structlog.contextvars.clear_contextvars()
    yield
    structlog.contextvars.clear_contextvars()


def run_middleware(**headers: str) -> tuple[HttpResponse, dict]:
    """Run the middleware and return the response plus the log context seen by the view."""
    seen: dict = {}

    def view(request: HttpRequest) -> HttpResponse:
        seen.update(structlog.contextvars.get_contextvars())
        return HttpResponse("ok")

    request = RequestFactory().get("/", headers=headers)
    response = RequestIDMiddleware(view)(request)
    return response, seen


# Middleware


def test_generates_request_id_when_header_is_missing():
    response, seen = run_middleware()

    request_id = response[REQUEST_ID_HEADER]
    assert len(request_id) == 32  # uuid4 hex
    assert seen["request_id"] == request_id


def test_reuses_valid_incoming_request_id():
    response, seen = run_middleware(**{REQUEST_ID_HEADER: "abc-123"})

    assert response[REQUEST_ID_HEADER] == "abc-123"
    assert seen["request_id"] == "abc-123"


@pytest.mark.parametrize(
    "bad_id",
    [
        "has spaces",
        "line\nbreak",
        'quote"s',
        "x" * 65,
    ],
)
def test_replaces_unsafe_incoming_request_id(bad_id):
    response, _ = run_middleware(**{REQUEST_ID_HEADER: bad_id})

    assert response[REQUEST_ID_HEADER] != bad_id
    assert len(response[REQUEST_ID_HEADER]) == 32


def test_does_not_leak_context_from_previous_request():
    structlog.contextvars.bind_contextvars(user_id=99)

    _, seen = run_middleware()

    assert "user_id" not in seen


# Celery propagation


def test_request_id_is_added_to_task_headers():
    structlog.contextvars.bind_contextvars(request_id="abc-123")
    headers: dict = {}

    add_request_id_to_headers(headers=headers)

    assert headers["request_id"] == "abc-123"


def test_no_header_outside_a_request():
    headers: dict = {}

    add_request_id_to_headers(headers=headers)

    assert "request_id" not in headers


def test_worker_binds_request_id_and_task_info():
    # A stand-in with only the attributes the handler reads.
    task = cast(
        "Task",
        SimpleNamespace(
            name="apps.core.tasks.ping", request=SimpleNamespace(request_id="abc-123")
        ),
    )

    bind_task_context(task_id="task-1", task=task)

    assert structlog.contextvars.get_contextvars() == {
        "request_id": "abc-123",
        "task_id": "task-1",
        "task_name": "apps.core.tasks.ping",
    }


# Log format


def make_formatter(log_format: str) -> logging.Formatter:
    config = build_logging_config(log_format, "INFO")["formatters"]["structlog"]
    factory = config.pop("()")
    return factory(**config)


def test_json_format_outputs_one_json_object_with_request_id():
    structlog.contextvars.bind_contextvars(request_id="abc-123")
    record = logging.LogRecord(
        "apps.test", logging.INFO, __file__, 1, "hello %s", ("world",), None
    )

    line = make_formatter("json").format(record)

    data = json.loads(line)
    assert data["event"] == "hello world"
    assert data["level"] == "info"
    assert data["logger"] == "apps.test"
    assert data["request_id"] == "abc-123"
    assert "timestamp" in data


def test_unknown_log_format_is_rejected():
    with pytest.raises(ValueError, match="LOG_FORMAT"):
        build_logging_config("xml", "INFO")
