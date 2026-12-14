"""Build the Swagger examples once, without a database connection."""
import json
from pathlib import Path

from .batch import PaymentBatch
from .money import format_amount

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
STARTING_CENTS = 5_000_000  # Checked against the payer in examples/seed.sql.


def _load_example(filename: str) -> tuple[dict, int]:
    body = json.loads((EXAMPLES / filename).read_text(encoding="utf-8"))
    batch = PaymentBatch.model_validate(body)
    return body, -batch.balance_changes()[batch.payer_firm_uuid]


def _usd(cents: int) -> str:
    return format_amount(cents, currency=True)


_valid, _cost = _load_example("request.json")
_rejected, _rejected_cost = _load_example("insufficient-funds.json")
_count, _remaining = divmod(STARTING_CENTS, _cost)

SWAGGER_EXAMPLES = {
    "valid": {
        "summary": f"Successful payment batch (requires {_usd(_cost)})",
        "value": _valid,
    },
    "insufficient_funds": {
        "summary": f"Insufficient funds (requires {_usd(_rejected_cost)})",
        "value": _rejected,
    },
}

DEMO_DESCRIPTION = (
    f"In the demo, Pinecrest starts with `{_usd(STARTING_CENTS)}`. Each click on **Execute** "
    f"sends a new payment request. After {_count} successful `{_usd(_cost)}` batches, "
    f"only `{_usd(_remaining)}` remains, so the next identical request returns `422`.\n\n"
    "Run `./verify.sh` from the repository root to test both examples on a fresh "
    "database without changing this demo."
)
