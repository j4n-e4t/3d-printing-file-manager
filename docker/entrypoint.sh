#!/usr/bin/env sh
set -eu

mkdir -p var/library

# Idempotent; safe on every container start.
python manage.py migrate --noinput

exec "$@"

