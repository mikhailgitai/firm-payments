def read_balances(connection):
    return [row[0] for row in connection.execute("SELECT balance_cents FROM firms ORDER BY id")]


def snapshot(connection):
    """Read the state visible to this connection, including its uncommitted changes."""
    balances = read_balances(connection)
    payments = connection.execute(
        "SELECT payer_firm_id, payee_firm_id, amount_cents, description FROM payments ORDER BY id"
    ).fetchall()
    return balances, payments
