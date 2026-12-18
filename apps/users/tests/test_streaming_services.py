"""GET/PUT /me/services/: the streaming services a user can watch on."""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.catalog.tests.factories import make_provider
from apps.users import services
from apps.users.tests.factories import make_user

pytestmark = pytest.mark.django_db

URL = reverse("users:my-services")


@pytest.fixture
def auth_client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


@pytest.fixture
def netflix():
    return make_provider("Netflix", display_priority=1, logo_path="/n.png")


@pytest.fixture
def max_():
    return make_provider("Max", display_priority=3)


def names(response):
    assert response.status_code == 200, response.data
    return [provider["name"] for provider in response.data["providers"]]


# API


def test_needs_login(api_client):
    for method in (api_client.get, api_client.put):
        response = method(URL, {"provider_ids": []})
        assert response.status_code == 401


def test_new_user_has_no_services(auth_client):
    response = auth_client.get(URL)

    assert response.status_code == 200
    assert response.data == {"providers": []}


def test_put_saves_and_returns_the_services(auth_client, user, netflix, max_):
    response = auth_client.put(URL, {"provider_ids": [max_.pk, netflix.pk]})

    assert response.data == {
        "providers": [
            {
                "id": netflix.pk,
                "name": "Netflix",
                "logo_url": "https://image.tmdb.org/t/p/w92/n.png",
            },
            {"id": max_.pk, "name": "Max", "logo_url": None},
        ]
    }
    assert set(user.streaming_services.all()) == {netflix, max_}
    assert names(auth_client.get(URL)) == ["Netflix", "Max"]  # best first


def test_put_replaces_the_whole_list(auth_client, netflix, max_):
    auth_client.put(URL, {"provider_ids": [netflix.pk, max_.pk]})

    response = auth_client.put(URL, {"provider_ids": [max_.pk]})

    assert names(response) == ["Max"]
    assert names(auth_client.get(URL)) == ["Max"]


def test_empty_list_clears_the_services(auth_client, user, netflix):
    auth_client.put(URL, {"provider_ids": [netflix.pk]})

    response = auth_client.put(URL, {"provider_ids": []})

    assert names(response) == []
    assert not user.streaming_services.exists()


def test_duplicates_are_ignored(auth_client, netflix):
    response = auth_client.put(URL, {"provider_ids": [netflix.pk, netflix.pk]})

    assert names(response) == ["Netflix"]


def test_unknown_ids_are_400_and_change_nothing(auth_client, user, netflix):
    auth_client.put(URL, {"provider_ids": [netflix.pk]})

    response = auth_client.put(URL, {"provider_ids": [netflix.pk, 999998, 999999]})

    assert response.status_code == 400
    assert response.data["error"]["details"] == {
        "provider_ids": ["Unknown provider IDs: [999998, 999999]."]
    }
    assert list(user.streaming_services.all()) == [netflix]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"provider_ids": "16"},
        {"provider_ids": ["netflix"]},
        {"provider_ids": [0]},
        {"provider_ids": None},
    ],
)
def test_malformed_bodies_are_400(auth_client, body):
    response = auth_client.put(URL, body)

    assert response.status_code == 400
    assert response.data["error"]["code"] == "validation_error"
    assert "provider_ids" in response.data["error"]["details"]


def test_users_only_see_their_own_services(auth_client, netflix, max_):
    other = make_user("bob@example.com")
    other.streaming_services.set([max_])

    auth_client.put(URL, {"provider_ids": [netflix.pk]})

    assert names(auth_client.get(URL)) == ["Netflix"]
    assert list(other.streaming_services.all()) == [max_]


def test_changing_country_keeps_the_services(auth_client, netflix):
    auth_client.put(URL, {"provider_ids": [netflix.pk]})

    auth_client.patch(reverse("users:me"), {"country": "US"})

    assert names(auth_client.get(URL)) == ["Netflix"]


def test_get_is_one_query_however_many_services(
    auth_client, user, django_assert_num_queries
):
    # force_authenticate skips the user lookup: one query for the services.
    user.streaming_services.set([make_provider(f"Service {i}") for i in range(20)])

    with django_assert_num_queries(1):
        response = auth_client.get(URL)

    assert len(response.data["providers"]) == 20


# Service


def test_service_caps_the_number_of_services(user, monkeypatch):
    monkeypatch.setattr(services, "MAX_STREAMING_SERVICES", 2)
    ids = [make_provider(f"P{i}").pk for i in range(3)]

    with pytest.raises(ValidationError) as exc:
        services.set_streaming_services(user, ids)

    assert exc.value.message_dict == {"provider_ids": ["Choose at most 2 services."]}
    assert not user.streaming_services.exists()


def test_deleting_a_provider_removes_it_from_users(user, netflix, max_):
    services.set_streaming_services(user, [netflix.pk, max_.pk])

    netflix.delete()

    assert list(user.streaming_services.all()) == [max_]


def test_admin_user_page_shows_the_services_picker(admin_client, user, netflix):
    user.streaming_services.set([netflix])

    response = admin_client.get(reverse("admin:users_user_change", args=[user.pk]))

    assert response.status_code == 200
    assert 'name="streaming_services"' in response.content.decode()
