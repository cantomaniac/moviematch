import re
import uuid
from collections.abc import Callable

import structlog
from django.http import HttpRequest, HttpResponse

REQUEST_ID_HEADER = "X-Request-ID"

# Accept a caller's ID only if it is short and plain, so nobody can push
# arbitrary text (newlines, fake log fields) into our logs.
VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{1,64}")


class RequestIDMiddleware:
    """Give every request an ID, log it on every line, and return it.

    Reuses the caller's X-Request-ID (from a proxy or the frontend) when it is
    valid, so one ID can follow a request across services.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        if VALID_REQUEST_ID.fullmatch(incoming):
            request_id = incoming
        else:
            request_id = uuid.uuid4().hex

        # Clear first: the server may reuse this thread/context from an
        # earlier request. Not cleared afterwards, so the server's access log
        # line (written after the response) still carries the ID.
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        response = self.get_response(request)
        response[REQUEST_ID_HEADER] = request_id
        return response
