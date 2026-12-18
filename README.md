# MovieMatch

[![CI](https://github.com/cantomaniac/moviematch/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/cantomaniac/moviematch/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![Django 5.2](https://img.shields.io/badge/django-5.2%20LTS-0c4b33)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
![mypy](https://img.shields.io/badge/types-mypy-2a6db2)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow)](LICENSE)

Stop scrolling, start watching: swipe through movies you can actually stream,
alone or together with your partner until you both like the same one.

> **Status:** in active development. The foundation (Docker stack, Celery,
> health checks, structured logging, CI) is in place; features are next.

## Quick start (Docker)

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
git clone https://github.com/cantomaniac/moviematch.git
cd moviematch
cp .env.example .env
```

Open `.env` and set `SECRET_KEY` to a long random string, for example the output of:

```bash
python -c "import secrets; print(secrets.token_urlsafe(50))"
```

Then start everything and create an admin account:

```bash
docker compose up -d
docker compose exec web python manage.py createsuperuser
```

The database is migrated automatically when `web` starts.

Load movies from TMDB. This needs `TMDB_API_TOKEN` in `.env`: create a free
account at themoviedb.org, then copy the **API Read Access Token** from
Settings → API.

```bash
make import                  # about 5,000 popular movies (250 pages × 20)
make import PAGES=10         # a quick 200 for trying things out
# without make:
docker compose exec web python manage.py import_movies --pages 250
```

The command only queues the work; the `worker` container does the import in
batches of 20 movies (`docker compose logs -f worker` to watch). Running it
again refreshes existing movies and never creates duplicates.
`--inline` runs everything in the command itself, with no worker needed.
Run `make help` to see the other shortcuts.

| What | URL |
|---|---|
| App | http://localhost:8000 |
| Admin | http://localhost:8000/admin/ |
| Health (live / ready) | http://localhost:8000/health/live/ · http://localhost:8000/health/ready/ |
| Mailpit (catches all outgoing email) | http://localhost:8025 |

### Services

| Service | What it does | Port |
|---|---|---|
| `web` | Django (`runserver` with auto-reload in development, Daphne in the production image) | 8000 |
| `worker` | Celery worker, queues `default` and `sync` | |
| `beat` | Celery Beat, periodic tasks stored in the database | |
| `db` | PostgreSQL 17 | 5432 |
| `redis` | Redis 7: Celery broker (DB 0), cache (DB 1), Channels (DB 2) | 6379 |
| `mailpit` | Fake SMTP server with a web UI | 1025, 8025 |

`docker-compose.override.yml` is applied automatically in development: it uses
the dev settings and mounts the source code, so code changes reload `web`.
Celery does not reload by itself; after changing a task run
`docker compose restart worker beat`.

### Everyday commands

```bash
docker compose up -d                 # start the stack
docker compose down                  # stop it (data stays in the pgdata volume)
docker compose logs -f web worker    # follow logs
docker compose exec web python manage.py shell
docker compose up -d --build         # rebuild after changing dependencies
```

## Development without Docker for Python

Run Django, tests and linters on your machine while Postgres, Redis and Mailpit
run in Docker. You need [uv](https://docs.astral.sh/uv/).

```bash
uv sync                              # create .venv with all dependencies
docker compose up -d db redis mailpit
uv run python manage.py migrate
uv run python manage.py runserver
uv run pre-commit install            # run the checks below on every commit
```

`.env` uses `localhost` URLs for this; inside Docker, `docker-compose.yml`
replaces them with the service names.

## Testing and code quality

```bash
uv run pytest                        # tests (needs db and redis running)
uv run ruff check .                  # lint
uv run ruff format .                 # format
uv run mypy .                        # type checks
uv run pre-commit run --all-files    # everything above plus file hygiene hooks
```

CI runs the same checks on every pull request and push to `main`: lint and
types, tests against real PostgreSQL and Redis, migration and system checks,
and a Docker image build.

## Observability

- **Health checks:** `/health/live/` (the process is up) and `/health/ready/`
  (PostgreSQL and Redis respond; returns 503 otherwise). The Docker image
  uses `/health/live/` as its `HEALTHCHECK`.
- **Structured logs** with structlog: coloured console output in development,
  JSON in production (`LOG_FORMAT=console|json`).
- **Request IDs:** every request gets an `X-Request-ID` (a valid incoming one is
  reused), which appears on every log line of that request, in the response
  header, and in the logs of Celery tasks queued during the request.

## Project structure

```
apps/
  core/      shared base model, health checks, logging, request IDs, Celery signals
  users/     custom user model with email login
config/
  settings/  base, dev, test, prod
  celery.py  Celery app
docker/      container entrypoint
```

## License

[MIT](LICENSE)
