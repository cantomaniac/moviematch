"""GET /questionnaire/ and the era and runtime constants behind it."""

import pytest
from django.urls import reverse

from apps.recommendations import questionnaire
from apps.recommendations.engine.moods import MOODS
from apps.recommendations.questionnaire import ERAS, LANGUAGES, RUNTIMES, Era, era_years

URL = reverse("recommendations:questionnaire")


@pytest.fixture
def auth_client(api_client, user):
    api_client.force_authenticate(user)
    return api_client


# API


@pytest.mark.django_db
def test_needs_login(api_client):
    response = api_client.get(URL)

    assert response.status_code == 401


@pytest.mark.django_db
def test_returns_every_option_from_the_code(auth_client):
    response = auth_client.get(URL)

    assert response.status_code == 200
    assert response.data["moods"] == [
        {"key": m.key, "label": m.label, "description": m.description} for m in MOODS
    ]
    assert response.data["eras"] == [
        {"key": e.key, "label": e.label, "year_min": e.year_min, "year_max": e.year_max}
        for e in ERAS
    ]
    assert response.data["runtimes"] == [
        {"max_runtime": r.max_runtime, "label": r.label} for r in RUNTIMES
    ]
    assert response.data["languages"] == [
        {"key": lang.key, "label": lang.label} for lang in LANGUAGES
    ]


@pytest.mark.django_db
def test_response_shows_the_spec_examples(auth_client):
    data = auth_client.get(URL).data

    assert data["moods"][0] == {
        "key": "cozy",
        "label": "Cozy",
        "description": "Warm, easy and comforting.",
    }
    assert {
        "key": "modern",
        "label": "2000 to 2015",
        "year_min": 2000,
        "year_max": 2015,
    } in data["eras"]
    assert {"max_runtime": 120, "label": "Up to 2 hours"} in data["runtimes"]


@pytest.mark.django_db
def test_a_new_option_in_code_shows_up_without_other_changes(auth_client, monkeypatch):
    extra = questionnaire.RuntimeOption(75, "Up to 75 minutes")
    monkeypatch.setattr(questionnaire, "RUNTIMES", (extra, *RUNTIMES))

    data = auth_client.get(URL).data

    assert data["runtimes"][0] == {"max_runtime": 75, "label": "Up to 75 minutes"}


@pytest.mark.django_db
def test_runs_no_queries(auth_client, django_assert_num_queries):
    with django_assert_num_queries(0):  # constants only; no lookups
        auth_client.get(URL)


# Eras


def test_every_era_choice_has_exactly_one_option():
    assert [option.era for option in ERAS] == list(Era)


def test_eras_match_the_spec():
    assert {option.key: (option.year_min, option.year_max) for option in ERAS} == {
        "any": (None, None),
        "classic": (None, 1979),
        "retro": (1980, 1999),
        "modern": (2000, 2015),
        "recent": (2016, None),
    }


@pytest.mark.parametrize("year", [1895, 1979, 1980, 1999, 2000, 2015, 2016, 2030])
def test_every_year_is_in_exactly_one_era_besides_any(year):
    matching = [
        option.key
        for option in ERAS
        if option.era != Era.ANY
        and (option.year_min is None or option.year_min <= year)
        and (option.year_max is None or year <= option.year_max)
    ]

    assert len(matching) == 1, (year, matching)


def test_era_years_lookup():
    assert era_years("retro") == (1980, 1999)
    assert era_years("any") == (None, None)
    with pytest.raises(KeyError):
        era_years("future")


# Runtimes


def test_runtimes_go_up_and_end_with_no_limit():
    limits = [option.max_runtime for option in RUNTIMES]

    assert limits[-1] is None
    numbers = [n for n in limits[:-1] if n is not None]
    assert len(numbers) == len(limits) - 1  # "No limit" only at the end
    assert numbers == sorted(set(numbers))  # rising, no repeats
    assert all(n > 0 for n in numbers)


def test_runtime_labels_are_unique():
    labels = [option.label for option in RUNTIMES]

    assert len(labels) == len(set(labels))


# Languages


def test_languages_start_with_any_and_are_unique():
    keys = [option.key for option in LANGUAGES]

    assert keys[0] == ""
    assert len(keys) == len(set(keys))
