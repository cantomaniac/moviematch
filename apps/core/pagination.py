"""Pagination styles shared by the API (spec §7.1).

Page numbers for lists people browse (the catalog); cursor pagination comes
later for lists that keep growing while you read them (swipe history).
"""

from rest_framework.pagination import PageNumberPagination


class PageNumber(PageNumberPagination):
    """`?page=2&page_size=20`; at most 100 per page."""

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100
