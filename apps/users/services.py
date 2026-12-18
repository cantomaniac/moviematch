"""User write operations, shared by the API and (later) the HTMX pages."""

from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import Provider
from apps.users.models import User

MAX_STREAMING_SERVICES = 50  # more than anyone has; stops absurd requests


def register_user(
    *, email: str, password: str, display_name: str = "", country: str = ""
) -> User:
    """Create an account, applying every model and password rule.

    Raises django.core.exceptions.ValidationError with field errors.
    """
    user = User(email=email, display_name=display_name, country=country)
    user.set_password(password)
    # Normalises email/country and checks field validators and constraints
    # (including the case-insensitive unique email).
    user.full_clean()

    try:
        # Checked after full_clean, so UserAttributeSimilarityValidator sees
        # the normalised email and display name.
        password_validation.validate_password(password, user)
    except ValidationError as exc:
        raise ValidationError({"password": exc.messages}) from exc

    try:
        with transaction.atomic():
            user.save()
    except IntegrityError as exc:
        # Two sign-ups with the same email at the same moment: both pass
        # full_clean, the database constraint stops the second one.
        raise ValidationError(
            {"email": ["A user with this email address already exists."]}
        ) from exc
    return user


PROFILE_FIELDS = ("display_name", "country")


def update_profile(user: User, **changes: str) -> User:
    """Change profile fields (only those given), with the model's validation.

    Raises django.core.exceptions.ValidationError with field errors.
    """
    unknown = set(changes) - set(PROFILE_FIELDS)
    if unknown:
        raise ValueError(f"Not profile fields: {sorted(unknown)}")
    if not changes:
        return user

    for field, value in changes.items():
        setattr(user, field, value)
    user.full_clean()  # normalises the country code ("pl" -> "PL")
    # Write only the changed columns, so a parallel update of other fields
    # (e.g. last_login) isn't overwritten with stale values.
    user.save(update_fields=list(changes))
    return user


def set_streaming_services(user: User, provider_ids: list[int]) -> list[Provider]:
    """Replace the user's services with exactly these providers.

    The whole set is sent every time (PUT), so the client never has to work
    out what to add or remove. Duplicates are ignored; an empty list clears it.
    Every ID must exist. They aren't checked against the user's country:
    deck filters combine country and services, so a service that isn't
    offered there just matches nothing, and changing country keeps the list.

    Raises django.core.exceptions.ValidationError with field errors.
    """
    wanted = set(provider_ids)
    if len(wanted) > MAX_STREAMING_SERVICES:
        raise ValidationError(
            {"provider_ids": [f"Choose at most {MAX_STREAMING_SERVICES} services."]}
        )
    providers = list(Provider.objects.filter(pk__in=wanted))
    unknown = wanted - {provider.pk for provider in providers}
    if unknown:
        raise ValidationError(
            {"provider_ids": [f"Unknown provider IDs: {sorted(unknown)}."]}
        )

    with transaction.atomic():
        user.streaming_services.set(providers)
    return sorted(providers, key=lambda p: (p.display_priority, p.name))
