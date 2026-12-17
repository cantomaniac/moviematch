import pytest
from django.urls import reverse

from apps.users.tests.factories import TEST_PASSWORD

REGISTER_URL = reverse("users:register")
TOKEN_URL = reverse("users:token")
REFRESH_URL = reverse("users:token-refresh")

AUTH_LIMIT = 10  # per minute, see REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]

pytestmark = pytest.mark.django_db


def post_many(client, url, times, data, **extra):
    return [client.post(url, data, **extra) for _ in range(times)]


def test_register_is_throttled_after_limit(api_client):
    data = {"email": "x@example.com", "password": "short"}  # fails fast, still counts

    responses = post_many(api_client, REGISTER_URL, AUTH_LIMIT + 1, data)

    assert all(r.status_code == 400 for r in responses[:AUTH_LIMIT])
    throttled = responses[-1]
    assert throttled.status_code == 429
    assert throttled.data["error"]["code"] == "throttled"
    assert int(throttled["Retry-After"]) > 0


def test_token_is_throttled_after_limit(api_client, user):
    data = {"email": "ann@example.com", "password": "wrong-password"}

    responses = post_many(api_client, TOKEN_URL, AUTH_LIMIT + 1, data)

    assert all(r.status_code == 401 for r in responses[:AUTH_LIMIT])
    assert responses[-1].status_code == 429


def test_throttled_login_rejects_even_the_right_password(api_client, user):
    wrong = {"email": "ann@example.com", "password": "wrong-password"}
    post_many(api_client, TOKEN_URL, AUTH_LIMIT, wrong)

    response = api_client.post(
        TOKEN_URL, {"email": "ann@example.com", "password": TEST_PASSWORD}
    )

    assert response.status_code == 429


def test_limit_is_per_ip_address(api_client):
    data = {"email": "x@example.com", "password": "short"}
    post_many(api_client, REGISTER_URL, AUTH_LIMIT, data, REMOTE_ADDR="10.0.0.1")

    other_ip = api_client.post(REGISTER_URL, data, REMOTE_ADDR="10.0.0.2")

    assert other_ip.status_code == 400  # not 429


def test_token_refresh_is_not_throttled(api_client):
    responses = post_many(
        api_client, REFRESH_URL, AUTH_LIMIT + 5, {"refresh": "not-a-token"}
    )

    assert all(r.status_code == 401 for r in responses)
