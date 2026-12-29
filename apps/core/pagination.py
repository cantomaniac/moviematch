"""Pagination styles shared by the API (spec §7.1).

Page numbers for lists people browse (the catalog); cursors for lists that
change while you read them (the watchlist).
"""

from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import NotFound
from rest_framework.pagination import (
    Cursor,
    CursorPagination,
    PageNumberPagination,
)
from rest_framework.request import Request


class PageNumber(PageNumberPagination):
    """`?page=2&page_size=20`; at most 100 per page."""

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


class NewestFirst(CursorPagination):
    """`?cursor=...&page_size=20`, by creation time; at most 100 per page.

    A cursor marks a place in the list, not a page number, so items added or
    removed while you scroll don't make others repeat or go missing. The ID
    settles the order of items created at the same moment.
    """

    ordering = ("-created_at", "-id")
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100

    def decode_cursor(self, request: Request) -> Cursor | None:
        """DRF checks that a cursor can be decoded, but not that its position
        is a creation time, so a made-up one would crash the query."""
        cursor = super().decode_cursor(request)
        if cursor is not None and cursor.position is not None:
            try:
                position = parse_datetime(str(cursor.position))
            except ValueError:  # the right format, but no such date
                position = None
            if position is None or position.tzinfo is None:
                raise NotFound(self.invalid_cursor_message)
        return cursor
