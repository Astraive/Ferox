#!/usr/bin/env sh
set -eu

root=$(CDPATH= cd -P "$(dirname "$0")/.." && pwd)
exec "$root/.githooks/run-python" "$root/scripts/configure-hooks.py" "$@"
