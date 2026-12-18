"""User read queries, shared by the API and (later) the HTMX pages."""

from django.db.models import QuerySet

from apps.catalog.models import Provider
from apps.users.models import User


def streaming_services(user: User) -> QuerySet[Provider]:
    """The user's services, most important first (same order as /providers/)."""
    return user.streaming_services.order_by("display_priority", "name")
