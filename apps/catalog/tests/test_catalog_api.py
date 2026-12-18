"""GET /movies/, /movies/{id}/, /genres/ and /providers/ (spec §7.2)."""

import datetime

import pytest
from django.urls import reverse

from apps.catalog.models import MovieAvailability
from apps.catalog.tests.factories import (
    make_availability,
    make_genre,
    make_movie,
    make_provider,
)

pytestmark = pytest.mark.django_db

MOVIES_URL = reverse("catalog:movie-list")
GENRES_URL = reverse("catalog:genre-list")
PROVIDERS_URL = reverse("catalog:provider-list")
Kind = MovieAvailability.Kind


def detail_url(movie):
    return reverse("catalog:movie-detail", args=[movie.pk])


@pytest.fixture
def auth_client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


@pytest.fixture(autouse=True)
def default_country(settings):
    settings.DEFAULT_COUNTRY = "PL"


def titles(response):
    assert response.status_code == 200, response.data
    return [movie["title"] for movie in response.data["results"]]


# Login


@pytest.mark.parametrize("url", [MOVIES_URL, GENRES_URL, PROVIDERS_URL])
def test_catalog_needs_login(api_client, url):
    response = api_client.get(url)

    assert response.status_code == 401
    assert response.data["error"]["code"] == "not_authenticated"


# List


def test_list_shows_a_movie_card(auth_client):
    drama, comedy = make_genre("Drama"), make_genre("Comedy")
    movie = make_movie(
        "About Time",
        release_date=datetime.date(2013, 9, 4),
        runtime=123,
        vote_average="7.8",
        vote_count=9000,
        poster_path="/poster.jpg",
    )
    movie.genres.set([drama, comedy])

    response = auth_client.get(MOVIES_URL)

    assert response.data["count"] == 1
    assert response.data["results"][0] == {
        "id": movie.pk,
        "title": "About Time",
        "year": 2013,
        "runtime": 123,
        "rating": 7.8,
        "vote_count": 9000,
        "poster_url": "https://image.tmdb.org/t/p/w342/poster.jpg",
        "genres": ["Comedy", "Drama"],  # Genre.Meta.ordering is by name
    }


def test_missing_date_and_poster_are_null(auth_client):
    make_movie("Untitled")

    card = auth_client.get(MOVIES_URL).data["results"][0]

    assert card["year"] is None
    assert card["poster_url"] is None


def test_most_popular_first_and_adult_titles_hidden(auth_client):
    make_movie("Niche", popularity=1)
    make_movie("Hit", popularity=90)
    make_movie("Adult", popularity=99, adult=True)

    assert titles(auth_client.get(MOVIES_URL)) == ["Hit", "Niche"]


def test_pages_of_20_by_default_and_page_size_capped_at_100(auth_client):
    for n in range(105):
        make_movie(f"Movie {n}")

    first = auth_client.get(MOVIES_URL)
    big = auth_client.get(MOVIES_URL, {"page_size": 500})

    assert first.data["count"] == 105
    assert len(first.data["results"]) == 20
    assert first.data["next"].endswith("?page=2")
    assert len(big.data["results"]) == 100


def test_pages_never_repeat_or_skip_movies_with_equal_popularity(auth_client):
    for n in range(7):
        make_movie(f"Tie {n}", popularity=5)

    seen = []
    for page in (1, 2, 3, 4):
        seen += titles(auth_client.get(MOVIES_URL, {"page_size": 2, "page": page}))

    assert sorted(seen) == [f"Tie {n}" for n in range(7)]


def test_page_past_the_end_is_404(auth_client):
    make_movie()

    response = auth_client.get(MOVIES_URL, {"page": 9})

    assert response.status_code == 404


# Filters


def test_filter_by_genre_lists_each_movie_once(auth_client):
    drama, comedy = make_genre("Drama"), make_genre("Comedy")
    make_movie("Both").genres.set([drama, comedy])
    make_movie("Drama only").genres.set([drama])
    make_movie("Comedy only").genres.set([comedy])

    assert sorted(titles(auth_client.get(MOVIES_URL, {"genre": drama.pk}))) == [
        "Both",
        "Drama only",
    ]


def test_filter_by_provider_uses_the_users_country(auth_client, user):
    netflix = make_provider("Netflix")
    on_netflix_pl = make_movie("Netflix PL")
    make_availability(on_netflix_pl, netflix, "PL")
    make_availability(make_movie("Netflix US"), netflix, "US")

    assert titles(auth_client.get(MOVIES_URL, {"provider": netflix.pk})) == [
        "Netflix PL"
    ]

    user.country = "US"
    user.save()
    assert titles(auth_client.get(MOVIES_URL, {"provider": netflix.pk})) == [
        "Netflix US"
    ]


@pytest.mark.parametrize(
    ("kind", "listed"),
    [
        (Kind.FLATRATE, True),
        (Kind.FREE, True),
        (Kind.ADS, True),
        (Kind.RENT, False),
        (Kind.BUY, False),
    ],
)
def test_provider_filter_means_you_can_stream_it(auth_client, kind, listed):
    store = make_provider("Store")
    make_availability(make_movie("Movie"), store, "PL", kind)

    assert titles(auth_client.get(MOVIES_URL, {"provider": store.pk})) == (
        ["Movie"] if listed else []
    )


def test_filter_by_year_rating_and_runtime(auth_client):
    make_movie(
        "Fits",
        release_date=datetime.date(2010, 1, 1),
        vote_average="7.0",
        runtime=100,
    )
    make_movie("Too old", release_date=datetime.date(1999, 12, 31), vote_average="8")
    make_movie("Too new", release_date=datetime.date(2021, 1, 1), vote_average="8")
    make_movie("Too weak", release_date=datetime.date(2010, 1, 1), vote_average="6.9")
    make_movie(
        "Too long",
        release_date=datetime.date(2010, 1, 1),
        vote_average="8",
        runtime=180,
    )
    make_movie("No date", vote_average="9")

    response = auth_client.get(
        MOVIES_URL,
        {"year_min": 2000, "year_max": 2020, "min_rating": 7, "max_runtime": 120},
    )

    assert titles(response) == ["Fits"]


def test_year_bounds_include_the_whole_year(auth_client):
    make_movie("New Year's Day", release_date=datetime.date(2010, 1, 1))
    make_movie("New Year's Eve", release_date=datetime.date(2010, 12, 31))

    response = auth_client.get(MOVIES_URL, {"year_min": 2010, "year_max": 2010})

    assert len(titles(response)) == 2


def test_search_matches_title_and_original_title(auth_client):
    make_movie("Spirited Away", original_title="千と千尋の神隠し")
    make_movie("Amélie", original_title="Le Fabuleux Destin d'Amélie Poulain")
    make_movie("Heat")

    assert titles(auth_client.get(MOVIES_URL, {"search": "spirited"})) == [
        "Spirited Away"
    ]
    assert titles(auth_client.get(MOVIES_URL, {"search": "fabuleux"})) == ["Amélie"]


def test_ordering_by_rating(auth_client):
    make_movie("Good", vote_average="7.5")
    make_movie("Best", vote_average="9.0")
    make_movie("Okay", vote_average="6.0")

    assert titles(auth_client.get(MOVIES_URL, {"ordering": "-rating"})) == [
        "Best",
        "Good",
        "Okay",
    ]


@pytest.mark.parametrize(
    "params",
    [
        {"genre": "drama"},
        {"year_min": 0},
        {"year_max": 99999},
        {"min_rating": 11},
        {"max_runtime": 0},
    ],
)
def test_bad_filter_values_are_400(auth_client, params):
    response = auth_client.get(MOVIES_URL, params)

    assert response.status_code == 400
    assert response.data["error"]["code"] == "validation_error"
    assert set(response.data["error"]["details"]) == set(params)


# Detail


def test_detail_lists_where_to_watch_in_my_country(auth_client):
    netflix = make_provider("Netflix", display_priority=1, logo_path="/n.png")
    canal = make_provider("Canal+", display_priority=5)
    movie = make_movie("Heat", overview="Cops and robbers.", backdrop_path="/b.jpg")
    make_availability(movie, canal, "PL", Kind.RENT)
    make_availability(movie, netflix, "PL", Kind.FLATRATE)
    make_availability(movie, netflix, "US", Kind.FLATRATE)  # other country

    data = auth_client.get(detail_url(movie)).data

    assert data["overview"] == "Cops and robbers."
    assert data["backdrop_url"] == "https://image.tmdb.org/t/p/w780/b.jpg"
    assert data["country"] == "PL"
    assert data["available_on"] == [
        {
            "provider": {
                "id": netflix.pk,
                "name": "Netflix",
                "logo_url": "https://image.tmdb.org/t/p/w92/n.png",
            },
            "kind": "flatrate",
        },
        {
            "provider": {"id": canal.pk, "name": "Canal+", "logo_url": None},
            "kind": "rent",
        },
    ]


def test_detail_follows_the_profile_country(auth_client, user):
    movie = make_movie()
    make_availability(movie, make_provider("Hulu"), "US")
    user.country = "US"
    user.save()

    data = auth_client.get(detail_url(movie)).data

    assert data["country"] == "US"
    assert [row["provider"]["name"] for row in data["available_on"]] == ["Hulu"]


def test_detail_of_a_missing_or_adult_movie_is_404(auth_client):
    adult = make_movie("Adult", adult=True)

    for url in (detail_url(adult), reverse("catalog:movie-detail", args=[999999])):
        response = auth_client.get(url)
        assert response.status_code == 404
        assert response.data["error"]["code"] == "not_found"


# Genres and providers


def test_genres_are_listed_by_name_without_pages(auth_client):
    make_genre("Thriller")
    make_genre("Animation")

    response = auth_client.get(GENRES_URL)

    assert response.status_code == 200
    assert [genre["name"] for genre in response.data] == ["Animation", "Thriller"]


def test_providers_streaming_in_my_country_best_first(auth_client):
    netflix = make_provider("Netflix", display_priority=1)
    max_ = make_provider("Max", display_priority=3)
    store = make_provider("Store", display_priority=2)
    us_only = make_provider("Hulu", display_priority=0)
    movie, other = make_movie("A"), make_movie("B")
    make_availability(movie, max_, "PL")
    make_availability(other, max_, "PL")  # two movies: Max still listed once
    make_availability(movie, netflix, "PL", Kind.ADS)
    make_availability(movie, store, "PL", Kind.BUY)  # can't stream it
    make_availability(movie, us_only, "US")

    response = auth_client.get(PROVIDERS_URL)

    assert response.status_code == 200
    assert [provider["name"] for provider in response.data] == ["Netflix", "Max"]


def test_providers_for_another_country(auth_client):
    make_availability(make_movie(), make_provider("Hulu"), "US")

    response = auth_client.get(PROVIDERS_URL, {"country": "us"})

    assert [provider["name"] for provider in response.data] == ["Hulu"]


def test_bad_country_is_400(auth_client):
    response = auth_client.get(PROVIDERS_URL, {"country": "POL"})

    assert response.status_code == 400
    assert "country" in response.data["error"]["details"]
