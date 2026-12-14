# AI conversations and review history

- [Codex conversations](codex.json)
- [ChatGPT design and planning discussion](chatgpt.json)
- [ChatGPT README review](chatgpt-review.json)
- [Independent code review](review-98cc19f/chatgpt.json) and [the exact attachment](review-98cc19f/firm-payments-98cc19f.txt)
- [ChatGPT review of the public repository at 0d18f85](review-0d18f85/chatgpt.json)
- [Recorded session times](implementation-time.json)

## Scope of the archive

The Codex transcript contains the user messages and visible replies, including
progress updates, through the latest archive snapshot. The ChatGPT files pair
the submitted prompts with the responses as displayed in the chat.

For this public copy, I removed local paths, browser profile names and private
chat links from the transcripts. The two Swagger screenshots are referenced
by filename only. The public Git history uses a GitHub email
alias, so the commit IDs differ. The reviewed snapshot `98cc19f` corresponds
to [1a1b156](https://github.com/mikhailgitai/firm-payments/commit/1a1b156eb8c6ed99ae2731bac0da6f062b28ebed).
The review attachment is unchanged.

## Design and implementation

I used ChatGPT to compare the implementation options and challenge the locking
strategy. I asked Codex to implement the agreed plan in separate commits.
Codex wrote the service and ran the tests. ChatGPT reviewed the wording of the project
README and, in a separate chat, reviewed the implementation at `98cc19f`.
Codex reproduced the three findings and tested the fixes.

## Reviews after publication

After publication, ChatGPT reviewed `0d18f85` from the public repository.
In a separate Codex session I requested another review of `0d18f85`, then
asked Codex to implement the fixes and review `574b17b` again. The same
session covers the follow-up tests and changes, including the experiment
that removed `ORDER BY id` from a disposable copy.

I asked Codex to review `897ae19` and fix two issues it found. Codex tested
`/ready` and payment requests with restricted PostgreSQL roles, then checked
the timeouts on pooled connections with different `PGOPTIONS` settings.

## Coverage and observability

Codex measured coverage at `eeed4e0`. Three extra cases covered the remaining
lines and branches, but the tests still passed when Codex changed `>` to
`>=` in the balance limit check on a temporary copy. A fourth case caught
that change. I asked Codex to add all four cases and run coverage in CI.

I asked Codex to check what the logs showed for successful and failed
requests at `3470647`. Codex added request timing, rejection reasons and
request IDs, then matched 226 HTTP responses to events from two API
processes in a disposable test environment.

## Verification and documentation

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

After the README update at `e3e3261`, I tried the demo in Swagger UI.
Codex traced the generated request to an older API container. After a rebuild,
the original example returned `422`. The database had kept three
successful batches, leaving the payer with $10,246.25. Codex reproduced
the fourth request in a test and added the required amounts to Swagger UI.

I also asked Codex to fix how the demo passes `PGOPTIONS` to the API.
It checked the connection settings in PostgreSQL with the defaults, an
override in `.env` and an exported shell variable.

## DRY review and self-assessment

I asked Codex to check `df5b464` for repeated logic. In a temporary copy,
it increased one invoice by a cent. The Swagger label stayed the same
and all 114 tests passed.

I asked Codex to fix all four findings. Swagger now calculates the totals
from the example requests. A new test checks that the rejected batch exceeds
the starting balance by exactly one cent. The test failed when Codex repeated
the one-cent increase. Codex also consolidated database error handling and
reused the same queries across tests. The API now uses its validation limits
in error messages and in OpenAPI.

I chose “Very proud” for the README. ChatGPT reviewed the wording of the
time entry and this log.
