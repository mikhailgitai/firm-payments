#!/bin/sh
set -eu
cd "$(dirname "$0")"

compose() {
    docker compose -p "firm-payments-test-$$" -f compose.test.yaml "$@"
}

trap 'compose down --volumes --rmi local' EXIT
trap 'exit 1' INT TERM
compose build
compose run --rm tests python -m pytest "$@"
