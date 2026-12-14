#!/bin/sh
set -eu
cd "$(dirname "$0")"

# Use the demo configuration with a fresh volume and a free loopback port.
export API_PORT=0
work=$(mktemp -d "${TMPDIR:-/tmp}/firm-verify-XXXXXXXX")
project=$(basename "$work" | tr '[:upper:]' '[:lower:]')
compose() {
    docker compose -p "$project" -f compose.yaml "$@"
}

cleanup() {
    result=$?
    if [ "$result" -ne 0 ]; then
        compose logs --tail 30 >&2 || true
    fi
    if ! compose down --volumes --rmi local >"$work/down.log" 2>&1; then
        cat "$work/down.log" >&2
        result=1
    fi
    rm -f "$work/up.log" "$work/down.log" "$work/body"
    rmdir "$work"
    if [ "$result" -eq 0 ]; then
        echo "8/8 checks passed"
    fi
    exit "$result"
}
trap cleanup EXIT
trap 'exit 1' INT TERM

check() {
    if [ "$2" != "$3" ]; then
        printf 'FAIL %s\nExpected: %s\nReceived: %s\n' "$1" "$2" "$3" >&2
        exit 1
    fi
    printf '✓ %s\n' "$1"
}

query() {
    compose exec -T db psql -XAt -v ON_ERROR_STOP=1 -U postgres -d payments -c "$1"
}

snapshot() {
    query 'SELECT array_agg(balance_cents ORDER BY id), (SELECT count(*) FROM payments) FROM firms'
}

request() {
    # Ignore user curl settings, including automatic retries.
    status=$(curl -q --noproxy '*' -sS --max-time 15 -o "$work/body" -w '%{http_code}' "$@")
}

echo "Starting an isolated demo..."
if ! compose up --build --wait --wait-timeout 90 >"$work/up.log" 2>&1; then
    tail -40 "$work/up.log" >&2
    exit 1
fi
base="http://$(compose port api 8000)"
bulk="$base/v1/payments/bulk"
request "$base/ready"
check "Service is ready" 204 "$status"
initial=$(snapshot)
check "Initial balances match the seed and there are no payments" '{5000000,50000,200000}|0' "$initial"

request -H 'Content-Type: application/json' --data-binary @examples/insufficient-funds.json "$bulk"
code=$(compose exec -T api python -c '
import json, sys
try:
    print(json.load(sys.stdin)["detail"]["code"])
except (ValueError, KeyError, TypeError):
    print("missing detail.code")
' <"$work/body")
check "Insufficient funds returns 422" '422 insufficient_funds' "$status $code"
check "Rejected batch leaves balances and payments unchanged" "$initial" "$(snapshot)"

request -H 'Content-Type: application/json' --data-binary @examples/request.json "$bulk"
if [ -s "$work/body" ]; then
    status="$status with a response body"
fi
check "Valid batch returns an empty 201" 201 "$status"
payments=$(query 'SELECT payer_firm_id, payee_firm_id, amount_cents, description FROM payments ORDER BY id')
check "All three payments match the request" '1|3|625000|Overflow returns, August 2026
1|3|580050|Amended returns, August 2026
1|2|120075|Bookkeeping cleanup, 3 clients' "$payments"
check "Payer and recipient balances are correct" '{3674875,170075,1405050}|3' "$(snapshot)"
check "Total balance is preserved" 5250000 "$(query 'SELECT sum(balance_cents) FROM firms')"
