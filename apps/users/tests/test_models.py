import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

User = get_user_model()

pytestmark = pytest.mark.django_db

PASSWORD = "correct-horse-battery-staple"


def build_user(**fields):
    """An unsaved user with an unusable password, ready for full_clean()."""
    user = User(**fields)
    user.set_unusable_password()
    return user


class TestUserManager:
    def test_create_user_lowercases_email_and_hashes_password(self):
        user = User.objects.create_user(email="Ann@Example.COM", password=PASSWORD)

        assert user.email == "ann@example.com"
        assert user.password != PASSWORD
        assert user.check_password(PASSWORD)
        assert not user.is_staff
        assert not user.is_superuser

    def test_create_user_without_email_raises(self):
        with pytest.raises(ValueError, match="email"):
            User.objects.create_user(email="", password=PASSWORD)

    def test_create_superuser_sets_staff_and_superuser(self):
        user = User.objects.create_superuser(
            email="admin@example.com", password=PASSWORD
        )

        assert user.is_staff
        assert user.is_superuser

    @pytest.mark.parametrize("flag", ["is_staff", "is_superuser"])
    def test_create_superuser_rejects_false_flags(self, flag):
        with pytest.raises(ValueError, match=flag):
            User.objects.create_superuser(
                email="admin@example.com", password=PASSWORD, **{flag: False}
            )


class TestUserModel:
    def test_logs_in_with_email_and_has_no_username(self):
        field_names = {field.name for field in User._meta.get_fields()}

        assert User.USERNAME_FIELD == "email"
        assert "username" not in field_names

    def test_full_clean_normalizes_email_and_country(self):
        user = build_user(email="Ann@Example.COM", country="pl")

        user.full_clean()

        assert user.email == "ann@example.com"
        assert user.country == "PL"

    @pytest.mark.parametrize("country", ["poland", "P1", "p"])
    def test_full_clean_rejects_invalid_country(self, country):
        user = build_user(email="ann@example.com", country=country)

        with pytest.raises(ValidationError) as exc_info:
            user.full_clean()

        assert "country" in exc_info.value.message_dict

    def test_full_clean_accepts_empty_country(self):
        build_user(email="ann@example.com", country="").full_clean()

    def test_full_clean_rejects_invalid_email(self):
        user = build_user(email="not-an-email")

        with pytest.raises(ValidationError) as exc_info:
            user.full_clean()

        assert "email" in exc_info.value.message_dict

    def test_full_clean_rejects_email_differing_only_in_case(self):
        User.objects.create_user(email="ann@example.com", password=PASSWORD)
        user = build_user(email="ANN@example.com")

        with pytest.raises(ValidationError):
            user.full_clean()


class TestUserDatabaseConstraints:
    """These bypass full_clean() on purpose: the database must still refuse bad data."""

    def test_database_rejects_email_differing_only_in_case(self):
        User.objects.create_user(email="ann@example.com", password=PASSWORD)

        with pytest.raises(IntegrityError), transaction.atomic():
            User.objects.create(email="ANN@example.com")

    def test_database_rejects_invalid_country(self):
        with pytest.raises(IntegrityError), transaction.atomic():
            User.objects.create(email="bob@example.com", country="pl")
