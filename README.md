# Firm payments

One firm can pay several others in a single request to `POST /v1/payments/bulk`.
The service either records every payment and updates every balance, or rolls back the batch.

## Technology stack

The API runs on Python 3.13. FastAPI uses the same models to validate
requests and generate the OpenAPI schema. Each batch runs in one
PostgreSQL 16 transaction. With psycopg 3, the service uses explicit SQL
to lock firms in the same order across all API instances.

Docker Compose starts the API and PostgreSQL for both the demo and the
pytest suite. The concurrency tests use two API instances sharing one
database to check that competing transfers cannot overdraw a payer.

## Verify the demo

From the repository root, run this with Docker Compose v2 or newer and curl.

```sh
./verify.sh
```

The script starts `compose.yaml` on a free local port, sends both examples over
HTTP and checks the resulting payments and balances in PostgreSQL.
A successful run exits with code 0 and prints the following output.

```text
Starting an isolated demo...
✓ Service is ready
✓ Initial balances match the seed and there are no payments
✓ Insufficient funds returns 422
✓ Rejected batch leaves balances and payments unchanged
✓ Valid batch returns an empty 201
✓ All three payments match the request
✓ Payer and recipient balances are correct
✓ Total balance is preserved
8/8 checks passed
```

A failed check exits with a nonzero code.
Each run removes its own containers and volume. You can repeat it while the
manual demo is running.

## Run the example

From the repository root, start the demo with Docker Compose v2 or newer.
PostgreSQL loads the schema and example firms when it creates the volume.
Compose waits for `GET /ready`. The probe checks that the transaction allows
writes and that the database role can read firm IDs, UUIDs and balances,
update balances and insert all four payment fields. It checks column privileges
without changing data or requiring read access to payment history.
It returns `204` on success and `503` if a check fails.

```sh
docker compose up --build --wait
```

Open [Swagger UI](http://localhost:8000/docs) or use curl. To change the host port,
set `API_PORT` in `.env` and adjust the URL. Start with a fresh demo database.

In Swagger UI, expand `POST /v1/payments/bulk` and click **Try it out**.
Choose an example from the dropdown and click **Execute**. Both examples
use the seeded firms. Each click sends a real request, just like the curl
commands below. Run the successful batch only once.

### Reject a batch that exceeds the balance by one cent

Pinecrest has $50,000.00. It can cover either invoice on its own, but the
two together cost $50,000.01.

```sh
curl -i -H 'Content-Type: application/json' --data-binary @examples/insufficient-funds.json http://localhost:8000/v1/payments/bulk
docker compose exec db psql -U postgres -d payments -c 'SELECT name, balance_cents FROM firms ORDER BY id' -c 'SELECT count(*) FROM payments'
```

Expect `422` with `detail.code` set to `insufficient_funds`. There should be
zero payments. All three balances should still match the **Before** column below.

### Submit the original batch once

**Don't retry automatically after a timeout.** The server can finish the
payment after the client stops waiting. Each POST is a new instruction,
so sending the same request again can debit the payer twice.

```sh
curl -i -H 'Content-Type: application/json' --data-binary @examples/request.json http://localhost:8000/v1/payments/bulk
docker compose exec db psql -U postgres -d payments -c 'SELECT name, balance_cents FROM firms ORDER BY id' -c 'SELECT * FROM payments ORDER BY id'
```

Expect an empty `201 Created` response and three payment rows. Nair receives two
payments. The service credits its balance once for the combined 1,205,050 cents.

| Firm | Before (cents) | After (cents) |
| --- | ---: | ---: |
| Pinecrest CPA Group | 5,000,000 | 3,674,875 |
| Lopez Bookkeeping | 50,000 | 170,075 |
| Nair Tax Services | 200,000 | 1,405,050 |

Use `docker compose down` to stop the demo. To start over with fresh sample data,
use `docker compose down --volumes` only if you want to delete the demo database.

## Run the tests

```sh
./test.sh
./test.sh tests/test_concurrency.py -v
./test.sh --coverage
```

Each run builds a separate Compose project with a disposable PostgreSQL database.
The script waits for both API processes to start and removes the test environment
on exit. It leaves the demo running with its balances intact.

With `--coverage`, the script combines line and branch coverage of `app/`
from pytest and both API processes. Open `coverage/html/index.html` to see
which lines ran.

On pull requests and pushes to `main`, the
[Tests workflow on GitHub Actions](https://github.com/mikhailgitai/firm-payments/actions/workflows/tests.yml)
runs `./verify.sh` before `./test.sh --coverage`. Open a successful run to
see line and branch coverage by module in the job summary. To download
the HTML report and `coverage.json`, sign in to GitHub and select
**coverage** under **Artifacts** on the run summary page.

## Why the transaction works

FastAPI validates the request before the synchronous handler takes a connection.
The handler calculates one net balance change per firm, keeping every
original entry for the payment history. For a batch of N payments covering M
firms, aggregation takes O(N) time and O(M) extra space.

The service uses one PostgreSQL transaction at `READ COMMITTED` with three data queries.

1. Lock every participant with `ORDER BY id FOR UPDATE`. Check that every firm
   exists, that the payer can fund the entire batch and that every resulting
   balance fits in an integer. A concurrent request that debits the same firm
   waits for the lock, then checks the updated balance.
2. Update M balances from the aggregated changes in one statement.
3. Insert N payments with their individual amounts and descriptions. Return
   `201` only once PostgreSQL has confirmed the commit.

Locking the payer first would let two opposite transfers each hold the row
the other needs. All instances lock rows in the same order by immutable ID.
Payments to a popular recipient still contend on its row. With one database
and no external calls, a synchronous handler keeps the transaction easy to follow.

## What the tests establish

Two concurrent requests can finish sequentially even if a test starts them
together. The concurrency test locks a recipient row using a separate database connection.
It checks `pg_blocking_pids()` to see the first API waiting for that session and
the second API waiting for the first. Only then does it release the row.
Two $80 requests against $100 must produce one payment and a $20 balance.
The opposite-transfer test runs twice, swapping which firm pays first.
Starting with the higher ID catches a regression where each transfer locks its
payer first instead of taking both locks in ID order.

Another test puts firm 2 before firm 1 on disk and forces a sequential scan.
While the payment is waiting for firm 2, a separate connection checks that
firm 1 is already locked. This catches a missing `ORDER BY id` even when
the sample data would normally be read in ID order.

The rollback test reads the updated balances inside the transaction, then
forces an insert failure with a test-only constraint. An independent connection
checks that all balances and payments match their original state.

Test triggers also make PostgreSQL skip a balance update or a payment insert
without raising an error. Both cases must roll back the batch. A deferred
trigger tests an explicit rejection at commit. A separate boundary test
credits the last cent a recipient can accept and checks that one more cent
would fail without changing either balance.

## Assumptions and failure handling

- One batch holds 1 to 1,000 payments. Repeated recipients and identical entries
  are valid. A firm cannot pay itself. Descriptions are required and can contain
  up to 256 Unicode code points.
- The API returns `413` for bodies over 4 MiB, including streamed requests.
  This leaves room for 1,000 full-length descriptions even when a JSON encoder
  escapes each character as a UTF-16 surrogate pair.
- Each key must appear only once within a JSON object. If a payment specifies
  two amounts, the API rejects the whole batch with `400`.
- Unknown fields on the batch or any payment reject the whole request with
  `422`. This includes options the API doesn't support, such as `dry_run` or `currency`.
- The endpoint accepts no query parameters. For example, a valid batch sent to
  `/v1/payments/bulk?dry_run=true` returns `400` without debiting the payer.
- Amounts are positive USD strings of up to 32 characters with at most two
  fractional digits. The parser converts digits directly to cents. The largest
  supported amount or balance is $21,474,836.47, the limit of the supplied
  integer columns. Firm UUIDs are stored as canonical lowercase text.
- Reading the body can fail before validation. For example, an integer literal
  beyond Python's digit limit produces `400` with a string in `detail`.
- For `422`, check the shape of `detail`. A list contains validation errors,
  each with `loc`, `type` and `msg`. This includes JSON syntax errors. The API
  omits rejected values so that invalid Unicode or numbers won't break the
  error response. An object contains a business rejection with a `message`
  and a `code` such as `insufficient_funds`, `firm_not_found` or `balance_overflow`.
- Each process can use up to 10 database connections with 20 queued waiters.
  The demo allows 2 seconds to acquire a connection, 2 seconds per lock wait
  and 5 seconds per SQL statement. The API reads `PGOPTIONS` so you can set
  `lock_timeout` and `statement_timeout` independently. For example,
  `PGOPTIONS="-c lock_timeout=750"` limits lock waits to 750 ms and keeps
  the 5-second statement timeout.
- Check `Content-Type` before parsing `500` or `503` responses. If an update or
  insert affects fewer rows than expected, the API rolls back the batch and returns
  JSON with `detail.code` set to `database_error`. The corresponding log event
  includes `operation`, `expected_rows` and `actual_rows`. An unhandled exception
  can produce `Internal Server Error` as `text/plain`.
- For pool exhaustion or a database timeout, the API returns `503` with
  `detail.code` set to `database_busy` in JSON. Uvicorn can return the same
  status with `Service Unavailable` as `text/plain`
  when it reaches its concurrency limit.

## Observability

Run `docker compose logs -f api` and look for the JSON message after the
log level. The API generates a fresh `X-Request-ID` response header for each
request, even if the caller supplies one. Match it to `request_id` in the
request and database events. It has no effect on retries.

Count one `request_completed` event per response. Filter by `method=POST`
and `route=/v1/payments/bulk` across all instances in the same time window.
Divide the number of `201` responses by this total for the success rate and
the number of `5xx` responses by it for the server error rate. A `422` has
either `outcome=validation_error` or `outcome=business_rejected` with a
`reason` such as `insufficient_funds`.

Use `duration_ms` for latency percentiles by outcome. Timing starts when
the application receives the request and ends when it hands the last
response chunk to Uvicorn.
On success, `batch_committed` reports `pool_ms` separately from
`transaction_ms`, which includes `lock_query_ms`. Track
`commit_outcome_unknown` separately because the batch may have committed.

The containers disable Uvicorn access logs to keep raw URLs out of the logs.
Application events omit request bodies and query strings. Use the load
balancer's logs for client-facing latency and requests that never reach
the application, including Uvicorn's own concurrency-limit `503` responses.

## Remaining work

If the database connection drops during commit, the service may not know
whether the payment went through. It reports `500` with `commit_outcome_unknown`
when it detects this case and never resubmits the transaction. The test simulates
a missing acknowledgement after a real commit. A caller repeating the request
can pay twice. Before supporting retries, I'd add a caller-supplied idempotency
key and store the result with the payments in the same transaction.

The demo trusts the supplied payer UUID. A deployed service would authenticate
the caller and verify permission to debit that firm before processing a request.

## How AI was used

I used ChatGPT to compare the implementation options and challenge the locking
strategy. I asked Codex to implement the agreed plan in separate commits.
Codex wrote the service and ran the tests. ChatGPT reviewed the wording of this
README and, in a separate chat, reviewed the implementation at `98cc19f`.
Codex reproduced the three findings and tested the fixes.

After publication, ChatGPT reviewed `0d18f85` from the public repository.
In a separate Codex session I requested another review of `0d18f85`, then
asked Codex to implement the fixes and review `574b17b` again. The same
session covers the follow-up tests and changes, including the experiment
that removed `ORDER BY id` from a disposable copy.

I asked Codex to review `897ae19` and fix two issues it found. Codex tested
`/ready` and payment requests with restricted PostgreSQL roles, then checked
the timeouts on pooled connections with different `PGOPTIONS` settings.

Codex measured coverage at `eeed4e0`. Three extra cases covered the remaining
lines and branches, but the tests still passed when Codex changed `>` to
`>=` in the balance limit check on a temporary copy. A fourth case caught
that change. I asked Codex to add all four cases and run coverage in CI.

I asked Codex to check what the logs showed for successful and failed
requests at `3470647`. Codex added request timing, rejection reasons and
request IDs, then matched 226 HTTP responses to events from two API
processes in a disposable test environment.

In the final review of `4839bc7`, Codex used PostgreSQL triggers to skip
one balance update or payment insert. Both batches rolled back, but the
API returned plain text where clients expected JSON. I asked Codex to fix
the response and the log labels for the built-in documentation pages.
Codex verified the JSON errors and rollbacks over HTTP, then matched
the route labels to requests on both API instances.

I asked Codex to try the demo at `6125505` and make it easier to verify.
Codex added two examples to Swagger UI and set up CI to run `./verify.sh`.
It ran the check twice alongside an existing demo and confirmed that the
original balances and payments stayed the same. In separate copies, the
check caught a one-cent error in the seed and a `422` with the wrong reason.

- [Codex conversations](ai/codex.json)
- [ChatGPT design and planning discussion](ai/chatgpt.json)
- [ChatGPT README review](ai/chatgpt-review.json)
- [Independent code review](ai/review-98cc19f/chatgpt.json) and [the exact attachment](ai/review-98cc19f/firm-payments-98cc19f.txt)
- [ChatGPT review of the public repository at 0d18f85](ai/review-0d18f85/chatgpt.json)

The Codex transcript contains the user messages and visible replies, including
progress updates, through the latest archive snapshot. The ChatGPT files pair
the submitted prompts with the responses as displayed in the chat.

For this public copy, I removed local paths, browser profile names and private
chat links from the transcripts. The public Git history uses a GitHub email
alias, so the commit IDs differ. The reviewed snapshot `98cc19f` corresponds
to [1a1b156](https://github.com/mikhailgitai/firm-payments/commit/1a1b156eb8c6ed99ae2731bac0da6f062b28ebed).
The review attachment is unchanged.

## Time and self-assessment

**Time spent.** About 2 hours and 52 minutes in recorded AI sessions through
the latest snapshot. The [timing log](ai/implementation-time.json) counts
ChatGPT consultations within Codex sessions once. It excludes time between
sessions, offline work and the push and CI run for this snapshot.

**How proud are you of your work?** Pending my review.
