# Shortcuts for everyday commands. On Windows without `make`, run the command
# after each target by hand (they are plain docker compose / uv commands).

PAGES ?= 250

.PHONY: help up down build logs migrate import shell test lint

help:  ## List the targets
	@grep -E "^[a-z]+:.*## " $(MAKEFILE_LIST) | awk -F ":.*## " '{printf "  %-8s %s\n", $$1, $$2}'

up:  ## Start the stack
	docker compose up -d

down:  ## Stop the stack (data stays in the volumes)
	docker compose down

build:  ## Rebuild images and restart (after changing dependencies)
	docker compose up -d --build

logs:  ## Follow web and worker logs
	docker compose logs -f web worker

migrate:  ## Apply database migrations
	docker compose exec web python manage.py migrate

import:  ## Import popular movies from TMDB (make import PAGES=10 for a quick one)
	docker compose exec web python manage.py import_movies --pages $(PAGES)

shell:  ## Django shell inside the web container
	docker compose exec web python manage.py shell

test:  ## Run the test suite
	uv run pytest

lint:  ## Run every pre-commit hook on all files
	uv run pre-commit run --all-files
