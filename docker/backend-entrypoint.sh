#!/bin/sh
# Container entrypoint for the AgriGuard backend.
#
# It never runs migrations or the storage bootstrap automatically. Run them as
# explicit one-shot commands, for example:
#   docker compose run --rm backend alembic upgrade head
#   docker compose --profile bootstrap run --rm storage-bootstrap
#
# `exec` replaces the shell so uvicorn is PID 1's child-free process and
# receives SIGTERM directly for a graceful shutdown.
set -eu

exec "$@"
