import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.users.models import User
from apps.users.tests.factories import TEST_PASSWORD, make_user

REGISTER_URL = reverse("users:register")
TOKEN_URL = reverse("users:token")
REFRESH_URL = reverse("users:token-refresh")
LOGOUT_URL = reverse("users:logout")

pytestmark = pytest.mark.django_db


def get_tokens(client: APIClient, email: str = "ann@example.com") -> dict[str, str]:
    response = client.post(TOKEN_URL, {"email": email, "password": TEST_PASSWORD})
    assert response.status_code == 200, response.data
    return response.data


# Register


def test_register_creates_user_and_hides_password(api_client):
    response = api_client.post(
        REGISTER_URL,
        {
            "email": "bob@example.com",
            "password": TEST_PASSWORD,
            "display_name": "Bob",
            "country": "PL",
        },
    )

    assert response.status_code == 201
    user = User.objects.get(email="bob@example.com")
    assert response.data == {
        "id": user.pk,
        "email": "bob@example.com",
        "display_name": "Bob",
        "country": "PL",
    }
    assert user.check_password(TEST_PASSWORD)


def test_register_normalises_email_and_country(api_client):
    response = api_client.post(
        REGISTER_URL,
        {"email": "  Bob@Example.COM ", "password": TEST_PASSWORD, "country": "pl"},
    )

    assert response.status_code == 201
    assert response.data["email"] == "bob@example.com"
    assert response.data["country"] == "PL"


def test_register_rejects_existing_email_in_any_case(api_client, user):
    response = api_client.post(
        REGISTER_URL, {"email": "ANN@example.com", "password": TEST_PASSWORD}
    )

    assert response.status_code == 400
    assert response.data["error"]["code"] == "validation_error"
    assert "email" in response.data["error"]["details"]


@pytest.mark.parametrize(
    "password",
    ["short1", "password123", "12345678901", "bob@example.com"],
    ids=["too-short", "common", "numeric", "same-as-email"],
)
def test_register_rejects_weak_passwords(api_client, password):
    response = api_client.post(
        REGISTER_URL, {"email": "bob@example.com", "password": password}
    )

    assert response.status_code == 400
    assert "password" in response.data["error"]["details"]
    assert not User.objects.filter(email="bob@example.com").exists()


def test_register_rejects_invalid_country(api_client):
    response = api_client.post(
        REGISTER_URL,
        {"email": "bob@example.com", "password": TEST_PASSWORD, "country": "P1"},
    )

    assert response.status_code == 400
    assert "country" in response.data["error"]["details"]


def test_register_requires_email_and_password(api_client):
    response = api_client.post(REGISTER_URL, {})

    assert response.status_code == 400
    assert set(response.data["error"]["details"]) == {"email", "password"}


# Token


def test_token_returns_access_and_refresh(api_client, user):
    tokens = get_tokens(api_client)

    assert set(tokens) == {"access", "refresh"}


def test_token_login_ignores_email_case(api_client, user):
    tokens = get_tokens(api_client, email=" ANN@Example.com")

    assert "access" in tokens


def test_token_with_wrong_password_is_401(api_client, user):
    response = api_client.post(
        TOKEN_URL, {"email": "ann@example.com", "password": "wrong-password"}
    )

    assert response.status_code == 401
    assert response.data["error"]["code"] == "not_authenticated"


def test_token_for_inactive_user_is_401(api_client, user):
    user.is_active = False
    user.save()

    response = api_client.post(
        TOKEN_URL, {"email": "ann@example.com", "password": TEST_PASSWORD}
    )

    assert response.status_code == 401


# Refresh


def test_refresh_rotates_and_blacklists_old_refresh(api_client, user):
    old = get_tokens(api_client)["refresh"]

    response = api_client.post(REFRESH_URL, {"refresh": old})
    assert response.status_code == 200
    assert response.data["refresh"] != old

    reused = api_client.post(REFRESH_URL, {"refresh": old})
    assert reused.status_code == 401
    assert reused.data["error"]["code"] == "not_authenticated"


def test_refresh_with_garbage_is_401(api_client):
    response = api_client.post(REFRESH_URL, {"refresh": "not-a-token"})

    assert response.status_code == 401


# Logout


def test_logout_blacklists_refresh_token(api_client, user):
    tokens = get_tokens(api_client)
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")

    response = api_client.post(LOGOUT_URL, {"refresh": tokens["refresh"]})
    assert response.status_code == 204

    refresh = api_client.post(REFRESH_URL, {"refresh": tokens["refresh"]})
    assert refresh.status_code == 401


def test_logout_without_access_token_is_401(api_client, user):
    tokens = get_tokens(api_client)

    response = api_client.post(LOGOUT_URL, {"refresh": tokens["refresh"]})

    assert response.status_code == 401
    assert response.data["error"]["code"] == "not_authenticated"
    assert response["WWW-Authenticate"].startswith("Bearer")


def test_logout_with_invalid_access_token_is_401(api_client):
    api_client.credentials(HTTP_AUTHORIZATION="Bearer not-a-token")

    response = api_client.post(LOGOUT_URL, {"refresh": "x"})

    assert response.status_code == 401
    assert response.data["error"]["code"] == "not_authenticated"


def test_logout_cannot_end_another_users_session(api_client, user):
    make_user(email="bob@example.com")
    ann = get_tokens(api_client)
    bob = get_tokens(api_client, email="bob@example.com")
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {ann['access']}")

    response = api_client.post(LOGOUT_URL, {"refresh": bob["refresh"]})

    assert response.status_code == 400
    # Bob's refresh token still works.
    assert api_client.post(REFRESH_URL, {"refresh": bob["refresh"]}).status_code == 200


def test_logout_with_invalid_refresh_is_400(api_client, user):
    tokens = get_tokens(api_client)
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")

    response = api_client.post(LOGOUT_URL, {"refresh": "not-a-token"})

    assert response.status_code == 400
    assert "refresh" in response.data["error"]["details"]
