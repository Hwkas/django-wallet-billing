#!/bin/sh
# Apply migrations (idempotent), then hand off to the container command.
set -e

if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
    python manage.py migrate --noinput
fi

exec "$@"
