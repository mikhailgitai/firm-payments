#!/bin/sh
set -eu
cd "$(dirname "$0")"

compose() {
    docker compose -p "firm-payments-test-$$" "$@"
}

export COMPOSE_FILE=compose.test.yaml
if [ "${1:-}" = "--coverage" ]; then
    export COMPOSE_FILE=compose.test.yaml:compose.coverage.yaml
fi

trap 'compose down --volumes --rmi local' EXIT
trap 'exit 1' INT TERM
compose build
if [ "${1:-}" != "--coverage" ]; then
    compose run --rm tests python -m pytest "$@"
    exit 0
fi

shift
compose run --rm tests coverage run --data-file=/measurements/.coverage.tests -m pytest "$@"
compose stop api-one api-two
mkdir -p coverage
compose run --rm --no-deps --user "$(id -u):$(id -g)" -v "$PWD/coverage:/reports" \
    tests python tests/coverage_report.py
