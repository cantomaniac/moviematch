import datetime
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.catalog.models import Movie, MovieAvailability
from apps.catalog.tests.factories import (
    make_availability,
    make_genre,
    make_movie,
    make_provider,
)

pytestmark = pytest.mark.django_db


def test_movie_str_includes_year_when_known():
    assert str(make_movie("About Time", release_date=datetime.date(2013, 9, 4))) == (
        "About Time (2013)"
    )
    assert str(make_movie("Untitled")) == "Untitled"


def test_visible_excludes_adult_movies():
    shown = make_movie("Shown")
    make_movie("Hidden", adult=True)

    assert list(Movie.objects.visible()) == [shown]


def test_movies_are_ordered_by_popularity():
    low = make_movie("Low", popularity=1.0)
    high = make_movie("High", popularity=99.5)

    assert list(Movie.objects.all()) == [high, low]


def test_genres_link_both_ways():
    drama = make_genre("Drama")
    movie = make_movie()
    movie.genres.add(drama)

    assert list(drama.movies.all()) == [movie]


@pytest.mark.parametrize("value", ["-0.1", "10.1"])
def test_vote_average_must_be_between_0_and_10(value):
    with pytest.raises(IntegrityError), transaction.atomic():
        make_movie(vote_average=Decimal(value))


def test_tmdb_id_is_unique():
    make_movie(tmdb_id=27205)

    with pytest.raises(IntegrityError), transaction.atomic():
        make_movie("Copy", tmdb_id=27205)


def test_availability_is_unique_per_movie_provider_country_kind():
    movie, netflix = make_movie(), make_provider()
    make_availability(movie, netflix)

    with pytest.raises(IntegrityError), transaction.atomic():
        make_availability(movie, netflix)

    # Same movie and provider, but another country or kind, is fine.
    make_availability(movie, netflix, country="DE")
    make_availability(movie, netflix, kind=MovieAvailability.Kind.RENT)
    assert movie.availability.count() == 3


# Two characters each: longer values never reach the check (the column is 2 wide).
@pytest.mark.parametrize("country", ["pl", "P1", "P "])
def test_availability_country_must_be_upper_case_iso2(country):
    with pytest.raises(IntegrityError), transaction.atomic():
        make_availability(make_movie(), make_provider(), country=country)


def test_availability_kind_must_be_a_known_value():
    with pytest.raises(IntegrityError), transaction.atomic():
        make_availability(make_movie(), make_provider(), kind="stream")


def test_deleting_a_movie_removes_its_availability():
    movie = make_movie()
    make_availability(movie, make_provider())

    movie.delete()

    assert MovieAvailability.objects.count() == 0


@pytest.mark.parametrize("model", ["genre", "provider", "movie", "movieavailability"])
def test_admin_pages_load(admin_client, model):
    movie = make_movie()
    make_availability(movie, make_provider())

    changelist = admin_client.get(reverse(f"admin:catalog_{model}_changelist"))
    add = admin_client.get(reverse(f"admin:catalog_{model}_add"))

    assert changelist.status_code == 200
    assert add.status_code == 200


def test_admin_movie_page_shows_availability_inline(admin_client):
    movie = make_movie()
    make_availability(movie, make_provider("Netflix"))

    response = admin_client.get(reverse("admin:catalog_movie_change", args=[movie.pk]))

    assert response.status_code == 200
    assert "Netflix" in response.content.decode()
