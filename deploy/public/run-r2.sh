#!/bin/sh
# The host's reviewed launcher supplies the existing database and binding settings.
set -eu
cd "${VE_WORKDIR:?Configure working directory}"
case "$1" in
  api)
    export COOKIE_SECURE=true
    export SANDBOX_TERMINAL_ORIGINS="${VE_PUBLIC_ORIGIN:?Configure exact HTTPS origin}"
    set -- -m uvicorn examples.datasette_preview:create_preview --factory --host 127.0.0.1 --port 18120 --no-access-log
    ;;
  maintain)
    test -f backend/preview_maintenance.py
    set -- -m preview_maintenance
    ;;
  *) exit 64 ;;
esac
exec "${VE_PYTHON:?Configure interpreter}" "${VE_LAUNCHER:?Configure reviewed launcher}" "$@"
