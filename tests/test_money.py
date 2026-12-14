import pytest

from app.payments import money


@pytest.mark.parametrize(
    "amount, expected",
    [
        ("100", 10_000),
        ("100.5", 10_050),
        ("100.05", 10_005),
        ("0.01", 1),
        ("0001.20", 120),
        ("21474836.47", money.MAX_CENTS),
    ],
)
def test_exact_cents(amount, expected):
    assert money.parse_cents(amount) == expected


@pytest.mark.parametrize(
    "amount",
    [
        "0", "0.00", "-10", "+10", "0.001", "1e3", "NaN", "1.", ".5", "1,23",
        "1\n", " 1", "", "１２", "21474836.48", "9" * 10_000, 10, 0.1, True, None,
    ],
)
def test_rejects_invalid_amounts(amount):
    with pytest.raises(ValueError):
        money.parse_cents(amount)


def test_error_messages_follow_amount_limits(monkeypatch):
    monkeypatch.setattr(money, "MAX_AMOUNT_LENGTH", 8)
    monkeypatch.setattr(money, "MAX_CENTS", 120_003)
    assert money.parse_cents("1200.03") == 120_003
    with pytest.raises(ValueError, match=r"between 0\.01 and 1200\.03$"):
        money.parse_cents("1200.04")
    with pytest.raises(ValueError, match="up to 8 characters"):
        money.parse_cents("000000001")
