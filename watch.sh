#!/bin/sh
# Run by the alarm the tower sets for itself.
cd "$(dirname "$0")" || exit 1
. ./env.sh
exec .venv/bin/python -m squawk.watch
