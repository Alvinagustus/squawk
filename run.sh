#!/bin/sh
# Starts the web app on the Sprite.
cd "$(dirname "$0")" || exit 1
. ./env.sh
exec .venv/bin/python -m uvicorn squawk.app:app --host 0.0.0.0 --port 8080
