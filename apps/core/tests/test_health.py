from unittest import mock

import pytest
import redis
from django.db import OperationalError
from django.urls import reverse

LIVE_URL = reverse("core:health-live")
READY_URL = reverse("core:health-ready")


def test_live_returns_ok_without_touching_dependencies(client):
    # No django_db mark: the test fails if the view queries the database.
    response = client.get(LIVE_URL)

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_live_is_not_cached(client):
    response = client.get(LIVE_URL)

    assert "no-cache" in response["Cache-Control"]


def test_live_rejects_post(client):
    response = client.post(LIVE_URL)

    assert response.status_code == 405


@pytest.mark.django_db
def test_ready_returns_ok_when_database_and_redis_respond(client):
    response = client.get(READY_URL)

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "checks": {"database": "ok", "redis": "ok"},
    }


@pytest.mark.django_db
def test_ready_returns_503_when_database_is_down(client):
    broken_connection = mock.Mock()
    broken_connection.cursor.side_effect = OperationalError("connection refused")

    with mock.patch("apps.core.health.connection", broken_connection):
        response = client.get(READY_URL)

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "checks": {"database": "error", "redis": "ok"},
    }


@pytest.mark.django_db
def test_ready_returns_503_when_redis_is_down(client):
    with mock.patch.object(
        redis.Redis, "ping", side_effect=redis.ConnectionError("connection refused")
    ):
        response = client.get(READY_URL)

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "checks": {"database": "ok", "redis": "error"},
    }
