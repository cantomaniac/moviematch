"""GET and POST /watchlist/."""

from base64 import b64encode
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.catalog.tests.factories import (
    make_availability,
    make_genre,
    make_movie,
    make_provider,
)
from apps.swipes.models import Swipe, WatchlistItem
from apps.swipes.services import swipe_record
from apps.users.tests.factories import make_user

pytestmark = pytest.mark.django_db

WATCHLIST = reverse("swipes:watchlist")


@pytest.fixture
def client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


def save(user, title: str, **fields) -> WatchlistItem:
    return WatchlistItem.objects.create(user=user, movie=make_movie(title), **fields)


def titles(response) -> list[str]:
    assert response.status_code == 200
    return [item["movie"]["title"] for item in response.json()["results"]]


def add(client, movie_id: Any):
    return client.post(WATCHLIST, {"movie_id": movie_id}, format="json")


def test_an_empty_watchlist(client):
    assert client.get(WATCHLIST).json() == {
        "next": None,
        "previous": None,
        "results": [],
    }


def test_a_liked_movie_shows_up_with_its_details(client, user):
    movie = make_movie("About Time")
    movie.genres.add(make_genre("Comedy"))
    swipe_record(user, movie_id=movie.pk, decision="like")

    [item] = client.get(WATCHLIST).json()["results"]

    assert set(item) == {"movie", "source", "added_at", "watched_at"}
    assert (item["movie"]["id"], item["movie"]["genres"]) == (movie.pk, ["Comedy"])
    assert (item["source"], item["watched_at"]) == ("solo", None)


def test_items_say_where_they_stream_on_your_services(client, user):
    netflix, disney = make_provider("Netflix"), make_provider("Disney Plus")
    user.streaming_services.add(netflix)
    movie = save(user, "About Time").movie
    make_availability(movie, netflix)
    make_availability(movie, netflix, country="US")
    make_availability(movie, disney)  # not one of the user's services

    [item] = client.get(WATCHLIST).json()["results"]

    assert item["movie"]["available_on"] == [
        {
            "provider": {"id": netflix.pk, "name": "Netflix", "logo_url": None},
            "kind": "flatrate",
        }
    ]


def test_newest_first_and_only_yours(client, user):
    save(user, "First")
    save(user, "Second")
    save(make_user("other@example.com"), "Theirs")

    assert titles(client.get(WATCHLIST)) == ["Second", "First"]


def test_adult_titles_are_never_listed(client, user):
    WatchlistItem.objects.create(user=user, movie=make_movie("Hidden", adult=True))

    assert titles(client.get(WATCHLIST)) == []


def test_removing_a_movie_while_scrolling_skips_nothing(client, user):
    items = [save(user, f"Movie {i}") for i in range(5)]
    first = client.get(WATCHLIST, {"page_size": 2})
    assert titles(first) == ["Movie 4", "Movie 3"]

    items[4].delete()

    # With page numbers everything would move up one and Movie 2 be skipped.
    second = client.get(first.json()["next"])
    assert titles(second) == ["Movie 2", "Movie 1"]


def test_movies_added_at_the_same_moment_all_show_up(client, user):
    for i in range(5):
        save(user, f"Movie {i}")
    WatchlistItem.objects.update(created_at=timezone.now())

    seen: list[str] = []
    url: str | None = f"{WATCHLIST}?page_size=2"
    while url:
        response = client.get(url)
        seen += titles(response)
        url = response.json()["next"]

    assert seen == [f"Movie {i}" for i in (4, 3, 2, 1, 0)]


@pytest.mark.parametrize(
    "position",
    [
        "p=abc",
        "p=2026-13-45",
        "p=2026-13-45 10:00:00+00:00",
        "p=2026-12-30",
        "p=",
        "p=%00",
    ],
)
def test_a_cursor_that_points_nowhere_is_a_404(client, position):
    """DRF decodes these, but the position inside isn't a creation time."""
    cursor = b64encode(position.encode()).decode()

    response = client.get(WATCHLIST, {"cursor": cursor})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_a_broken_cursor_is_a_404(client):
    assert client.get(WATCHLIST, {"cursor": "nonsense"}).status_code == 404


def test_the_query_count_is_flat(client, user):
    genre = make_genre("Comedy")

    def queries() -> int:
        with CaptureQueriesContext(connection) as captured:
            client.get(WATCHLIST, {"page_size": 100})
        return len(captured)

    save(user, "Only one").movie.genres.add(genre)
    one = queries()
    for i in range(49):
        save(user, f"Movie {i}").movie.genres.add(genre)

    assert one == queries() == 3  # items with their movies, genres, streams


def test_login_is_required(api_client):
    assert api_client.get(WATCHLIST).status_code == 401
    assert add(api_client, make_movie("About Time").pk).status_code == 401


# --- filters ---


@pytest.fixture
def mixed(user):
    now = timezone.now()
    save(user, "Liked")
    save(user, "Liked, watched", watched_at=now)
    save(user, "Matched", source="match")
    save(user, "Matched, watched", source="match", watched_at=now)


@pytest.mark.usefixtures("mixed")
@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ({}, ["Matched, watched", "Matched", "Liked, watched", "Liked"]),
        ({"watched": "true"}, ["Matched, watched", "Liked, watched"]),
        ({"watched": "false"}, ["Matched", "Liked"]),
        ({"source": "solo"}, ["Liked, watched", "Liked"]),
        ({"source": "match", "watched": "false"}, ["Matched"]),
        (
            {"source": "solo,match", "watched": "true"},
            ["Matched, watched", "Liked, watched"],
        ),
        ({"source": "match, collection"}, ["Matched, watched", "Matched"]),
        ({"source": "collection"}, []),
    ],
)
def test_filters(client, query, expected):
    assert titles(client.get(WATCHLIST, query)) == expected


@pytest.mark.usefixtures("mixed")
def test_the_next_page_keeps_the_filter(client):
    query = {"watched": "false", "source": "solo,match", "page_size": 1}
    first = client.get(WATCHLIST, query)

    second = client.get(first.json()["next"])

    assert titles(first) + titles(second) == ["Matched", "Liked"]
    assert second.json()["next"] is None


@pytest.fixture
def by_genre(user) -> dict[str, int]:
    """Three movies; returns the genre IDs by name."""
    comedy, drama, war = (make_genre(name) for name in ("Comedy", "Drama", "War"))
    save(user, "Funny").movie.genres.set([comedy])
    save(user, "Sad and funny").movie.genres.set([comedy, drama])
    save(user, "Sad", watched_at=timezone.now()).movie.genres.set([drama])
    return {genre.name: genre.pk for genre in (comedy, drama, war)}


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["Comedy"], ["Sad and funny", "Funny"]),
        # Any of them, and a movie with both shows once.
        (["Comedy", "Drama"], ["Sad", "Sad and funny", "Funny"]),
        (["Drama", "War"], ["Sad", "Sad and funny"]),
        (["War"], []),
    ],
)
def test_filter_by_genres(client, by_genre, names, expected):
    query = {"genre": ",".join(str(by_genre[name]) for name in names)}

    assert titles(client.get(WATCHLIST, query)) == expected


def test_repeating_a_filter_works_too(client, by_genre):
    query = {"genre": [by_genre["Comedy"], by_genre["Drama"]]}

    assert titles(client.get(WATCHLIST, query)) == ["Sad", "Sad and funny", "Funny"]


@pytest.mark.usefixtures("mixed")
def test_an_empty_filter_is_ignored(client):
    query = {"genre": "", "source": "", "watched": ""}

    assert len(titles(client.get(WATCHLIST, query))) == 4


def test_genres_combine_with_other_filters(client, by_genre):
    genres = f"{by_genre['Comedy']},{by_genre['Drama']}"
    query = {"genre": genres, "watched": "false"}

    assert titles(client.get(WATCHLIST, query)) == ["Sad and funny", "Funny"]


@pytest.mark.parametrize(
    "query",
    [
        {"watched": "maybe"},
        {"source": "friend"},
        {"source": "solo,friend"},
        {"genre": "comedy"},
        {"genre": "999999"},
        {"genre": "9" * 30},
    ],
)
def test_an_unknown_filter_value_is_a_400(client, query):
    response = client.get(WATCHLIST, query)

    assert response.status_code == 400
    assert list(response.json()["error"]["details"]) == list(query)


# --- adding by hand ---


def test_adding_a_movie(client, user):
    movie = make_movie("About Time")

    response = add(client, movie.pk)

    assert response.status_code == 201
    assert (response.json()["movie"]["id"], response.json()["source"]) == (
        movie.pk,
        "manual",
    )
    assert titles(client.get(WATCHLIST, {"source": "manual"})) == ["About Time"]
    assert not Swipe.objects.exists()  # not a swipe, so taste doesn't change


def test_the_added_movie_says_where_it_streams(client, user):
    netflix = make_provider("Netflix")
    user.streaming_services.add(netflix)
    movie = make_movie("About Time")
    make_availability(movie, netflix)

    [stream] = add(client, movie.pk).json()["movie"]["available_on"]

    assert stream["provider"]["name"] == "Netflix"


def test_adding_a_movie_that_is_already_there(client, user):
    movie = make_movie("About Time")
    swipe_record(user, movie_id=movie.pk, decision="like")

    response = add(client, movie.pk)

    assert (response.status_code, response.json()["source"]) == (200, "solo")
    assert user.watchlist.count() == 1


def test_a_movie_added_by_hand_survives_a_changed_swipe(client, user):
    movie = make_movie("About Time")
    add(client, movie.pk)

    swipe_record(user, movie_id=movie.pk, decision="like")
    swipe_record(user, movie_id=movie.pk, decision="skip")

    assert user.watchlist.get().source == "manual"


def test_adding_only_changes_your_own_list(client, user):
    movie = make_movie("About Time")
    other = make_user("other@example.com")
    WatchlistItem.objects.create(user=other, movie=movie, source="match")

    assert add(client, movie.pk).status_code == 201
    assert other.watchlist.get().source == "match"


@pytest.mark.parametrize("movie_id", [999_999, 0, "abc", None])
def test_an_unknown_movie_is_a_400(client, movie_id):
    response = add(client, movie_id)

    assert response.status_code == 400
    assert "movie_id" in response.json()["error"]["details"]


def test_adult_titles_cannot_be_added(client):
    assert add(client, make_movie("Hidden", adult=True).pk).status_code == 400
