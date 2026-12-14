#!/bin/sh
# Container entrypoint: wait for the database, optionally migrate, then run
# the command given to the container (CMD or the compose `command:`).
set -e

attempts=30
until python manage.py check --database default >/dev/null 2>&1; do
    attempts=$((attempts - 1))
    if [ "$attempts" -le 0 ]; then
        echo "Database is not reachable, giving up. Last error:" >&2
        # Run once more with output, so the real cause (which may not be the
        # database at all, e.g. an import error) shows up in the logs.
        python manage.py check --database default >&2 || true
        exit 1
    fi
    echo "Waiting for the database..."
    sleep 1
done

# Only the web service sets RUN_MIGRATIONS=1, so workers never migrate.
# Every other container (worker, beat) waits until web has applied them,
# otherwise it may query tables that don't exist yet.
if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
    python manage.py migrate --noinput
else
    attempts=60
    until python manage.py migrate --check >/dev/null 2>&1; do
        attempts=$((attempts - 1))
        if [ "$attempts" -le 0 ]; then
            echo "Migrations are still not applied, giving up. Last output:" >&2
            python manage.py migrate --check >&2 || true
            exit 1
        fi
        echo "Waiting for migrations..."
        sleep 2
    done
fi

exec "$@"
