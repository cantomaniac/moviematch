from typing import ClassVar

from django.contrib.auth.models import AbstractUser
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.functions import Lower

from .managers import UserManager, normalize_email_address

# Case-insensitive here because clean() upper-cases the code afterwards;
# the database constraint below enforces the stored, upper-case form.
country_code_validator = RegexValidator(
    regex=r"^[A-Za-z]{2}$",
    message="Enter a two-letter country code, for example PL.",
)


class User(AbstractUser):
    """A MovieMatch account. Users log in with their email address."""

    username = None  # type: ignore[assignment]
    email = models.EmailField("email address", unique=True)
    display_name = models.CharField(max_length=50, blank=True)
    country = models.CharField(
        max_length=2,
        blank=True,
        validators=[country_code_validator],
        help_text="ISO 3166-1 alpha-2 code, for example PL.",
    )
    streaming_services = models.ManyToManyField(
        "catalog.Provider",
        blank=True,
        related_name="subscribers",
        help_text="Services the user can watch on; decks can be limited to them.",
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    # Replaces AbstractUser's username-based manager, which the stubs type differently.
    objects: ClassVar[UserManager] = UserManager()  # type: ignore[assignment]

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                Lower("email"),
                name="users_user_email_ci_unique",
                violation_error_message="A user with this email address already exists.",
            ),
            models.CheckConstraint(
                condition=models.Q(country="") | models.Q(country__regex=r"^[A-Z]{2}$"),
                name="users_user_country_iso2",
                violation_error_message="Country must be a two-letter upper-case code.",
            ),
        ]

    def __str__(self) -> str:
        return self.email

    def clean(self) -> None:
        super().clean()
        self.email = normalize_email_address(self.email)
        self.country = self.country.strip().upper()
