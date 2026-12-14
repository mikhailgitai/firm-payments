import re

MAX_CENTS = 2_147_483_647
MAX_AMOUNT_LENGTH = 32
AMOUNT_PATTERN = r"^[0-9]+(?:\.[0-9]{1,2})?$"


def format_amount(cents: int, *, currency: bool = False) -> str:
    dollars, fraction = divmod(cents, 100)
    whole = f"${dollars:,}" if currency else str(dollars)
    return f"{whole}.{fraction:02d}"


def parse_cents(value: object) -> int:
    if not isinstance(value, str) or len(value) > MAX_AMOUNT_LENGTH:
        raise ValueError(
            f"Expected a dollar amount as a string of up to {MAX_AMOUNT_LENGTH} characters"
        )
    if not re.fullmatch(AMOUNT_PATTERN, value):
        raise ValueError("Expected dollars with at most two decimal places")

    dollars, _, fraction = value.partition(".")
    cents = int(dollars) * 100 + int(fraction.ljust(2, "0"))
    if not 0 < cents <= MAX_CENTS:
        raise ValueError(f"Amount must be between 0.01 and {format_amount(MAX_CENTS)}")
    return cents
