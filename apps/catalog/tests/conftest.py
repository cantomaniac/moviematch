import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import respx

from apps.catalog import tasks
from apps.catalog.tmdb import TMDBClient

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
TMDB_URL = "https://api.themoviedb.org/3"


@pytest.fixture
def tmdb_json() -> Callable[[str], Any]:
    """Load a saved TMDB response from tests/fixtures/tmdb/<name>.json."""
    return lambda name: json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


@pytest.fixture
def tmdb_api() -> Iterator[respx.MockRouter]:
    """Fake TMDB: any request that has no matching route fails the test."""
    with respx.mock(base_url=TMDB_URL) as router:
        yield router


@pytest.fixture
def tmdb_settings(settings: Any) -> None:
    """For code that builds its own TMDBClient from settings (tasks, commands)."""
    settings.TMDB_API_TOKEN = "test-token"
    settings.TMDB_BASE_URL = TMDB_URL
    settings.SUPPORTED_COUNTRIES = ["PL"]


@pytest.fixture
def sleeps() -> list[float]:
    """Waits the client asked for between retries (no real sleeping in tests)."""
    return []


@pytest.fixture
def tmdb(sleeps: list[float]) -> Iterator[TMDBClient]:
    with TMDBClient("test-token", base_url=TMDB_URL, sleep=sleeps.append) as client:
        yield client


@pytest.fixture
def run_batches_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run queued refresh_movie_batch tasks at once, as a worker would."""

    def delay(tmdb_ids: list[int], run_id: int | None = None) -> Any:
        return tasks.refresh_movie_batch.apply(
            args=[tmdb_ids], kwargs={"run_id": run_id}
        )

    monkeypatch.setattr(tasks.refresh_movie_batch, "delay", delay)
