#!/bin/sh
# Container entrypoint: wait for the database, optionally migrate, then run
# the command given to the container (CMD or the compose `command:`).
set -e

attempts=30
until python manage.py check --database default >/dev/null 2>&1; do
    attempts=$((attempts - 1))
    if [ "$attempts" -le 0 ]; then
        echo "Database is not reachable, giving up." >&2
        exit 1
    fi
    echo "Waiting for the database..."
    sleep 1
done

# Only the web service sets RUN_MIGRATIONS=1, so workers never migrate.
if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
    python manage.py migrate --noinput
fi

exec "$@"
