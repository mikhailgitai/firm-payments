import pytest

from app.payments.money import MAX_CENTS, parse_cents


@pytest.mark.parametrize(
    "amount, expected",
    [
        ("100", 10_000),
        ("100.5", 10_050),
        ("100.05", 10_005),
        ("0.01", 1),
        ("0001.20", 120),
        ("21474836.47", MAX_CENTS),
    ],
)
def test_exact_cents(amount, expected):
    assert parse_cents(amount) == expected


@pytest.mark.parametrize(
    "amount",
    [
        "0", "0.00", "-10", "+10", "0.001", "1e3", "NaN", "1.", ".5", "1,23",
        "1\n", " 1", "", "１２", "21474836.48", "9" * 10_000, 10, 0.1, True, None,
    ],
)
def test_rejects_invalid_amounts(amount):
    with pytest.raises(ValueError):
        parse_cents(amount)
