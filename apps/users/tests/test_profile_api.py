import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.users import services
from apps.users.models import User

ME_URL = reverse("users:me")

pytestmark = pytest.mark.django_db


@pytest.fixture
def auth_client(api_client: APIClient, user: User) -> APIClient:
    api_client.force_authenticate(user)
    return api_client


def test_me_returns_own_profile(auth_client, user):
    response = auth_client.get(ME_URL)

    assert response.status_code == 200
    assert response.data == {
        "id": user.pk,
        "email": "ann@example.com",
        "display_name": "Ann",
        "country": "",
    }


def test_me_requires_login(api_client):
    response = api_client.get(ME_URL)

    assert response.status_code == 401
    assert response.data["error"]["code"] == "not_authenticated"


def test_patch_updates_only_given_fields(auth_client, user):
    response = auth_client.patch(ME_URL, {"display_name": "Annie"})

    assert response.status_code == 200
    assert response.data["display_name"] == "Annie"
    user.refresh_from_db()
    assert user.display_name == "Annie"
    assert user.country == ""


def test_patch_normalises_country(auth_client, user):
    response = auth_client.patch(ME_URL, {"country": "pl"})

    assert response.status_code == 200
    assert response.data["country"] == "PL"
    user.refresh_from_db()
    assert user.country == "PL"


def test_patch_allows_clearing_country(auth_client, user):
    user.country = "PL"
    user.save()

    response = auth_client.patch(ME_URL, {"country": ""})

    assert response.status_code == 200
    assert response.data["country"] == ""


@pytest.mark.parametrize("country", ["P1", "p", "POL"])
def test_patch_rejects_invalid_country(auth_client, user, country):
    response = auth_client.patch(ME_URL, {"country": country})

    assert response.status_code == 400
    assert "country" in response.data["error"]["details"]
    user.refresh_from_db()
    assert user.country == ""


def test_patch_rejects_too_long_display_name(auth_client):
    response = auth_client.patch(ME_URL, {"display_name": "x" * 51})

    assert response.status_code == 400
    assert "display_name" in response.data["error"]["details"]


def test_patch_cannot_change_email(auth_client, user):
    response = auth_client.patch(
        ME_URL, {"email": "evil@example.com", "display_name": "Ann"}
    )

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.email == "ann@example.com"


def test_put_is_not_allowed(auth_client):
    response = auth_client.put(ME_URL, {"display_name": "Ann", "country": "PL"})

    assert response.status_code == 405
    assert response.data["error"]["code"] == "method_not_allowed"


def test_update_profile_rejects_non_profile_fields(user):
    with pytest.raises(ValueError, match="email"):
        services.update_profile(user, email="evil@example.com")
