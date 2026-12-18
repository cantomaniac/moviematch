"""Fill the catalog with TMDB's most popular movies.

    python manage.py import_movies --pages 250          # queue it for the worker
    python manage.py import_movies --pages 5 --inline   # run here, no worker needed

Each page is 20 movies, so --pages 250 imports about 5,000. Safe to run again:
existing movies are refreshed, never duplicated.
"""

import time
from argparse import ArgumentParser
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.catalog import services, tasks
from apps.catalog.models import SyncRun
from apps.catalog.tmdb import TMDBClient, TMDBError


class Command(BaseCommand):
    help = "Import TMDB's most popular movies (20 per page) into the catalog."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--pages",
            type=int,
            default=250,
            help=f"Pages of popular movies, 1-{services.MAX_DISCOVER_PAGES} "
            "(default 250, about 5,000 movies).",
        )
        parser.add_argument(
            "--inline",
            action="store_true",
            help="Run in this process instead of queueing Celery tasks. "
            "Slower, but needs no worker; handy for small imports.",
        )

    def handle(self, *args: Any, pages: int, inline: bool, **options: Any) -> None:
        if not 1 <= pages <= services.MAX_DISCOVER_PAGES:
            raise CommandError(
                f"--pages must be between 1 and {services.MAX_DISCOVER_PAGES}."
            )
        if inline:
            self._import_inline(pages)
        else:
            result = tasks.import_initial.delay(pages)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Queued the import of {pages} pages (task {result.id}). "
                    "The worker does the rest; follow it with "
                    "`docker compose logs -f worker`."
                )
            )

    def _import_inline(self, pages: int) -> None:
        start = time.monotonic()
        try:
            with TMDBClient() as tmdb:
                genres = services.sync_genres(tmdb)
                providers = services.sync_providers(tmdb)
                self.stdout.write(
                    f"Genres: {genres.as_dict()}. Providers: {providers.as_dict()}."
                )
                total = services.SyncStats()
                with services.track_sync(SyncRun.Kind.INITIAL) as run:
                    batches = services.discover_popular_ids(
                        tmdb, pages, tasks.BATCH_SIZE
                    )
                    for number, batch in enumerate(batches, start=1):
                        total += services.refresh_movies(batch, tmdb)
                        run.stats = total.as_dict() | {"pages": pages}
                        self.stdout.write(f"Batch {number}: {total.as_dict()}")
        except TMDBError as error:
            raise CommandError(f"TMDB failed: {error}") from error
        self.stdout.write(
            self.style.SUCCESS(
                f"Imported in {time.monotonic() - start:.0f}s: {total.as_dict()}"
            )
        )
