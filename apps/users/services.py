"""User write operations, shared by the API and (later) the HTMX pages."""

from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.users.models import User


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
