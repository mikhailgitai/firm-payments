import psycopg
import pytest


def test_seed_and_next_identity(db):
    rows = db.execute("SELECT id, balance_cents FROM firms ORDER BY id").fetchall()
    assert rows == [(1, 5_000_000), (2, 50_000), (3, 200_000)]
    row = db.execute(
        "INSERT INTO firms(name, balance_cents, uuid) VALUES ('New', 0, gen_random_uuid()) RETURNING id"
    ).fetchone()
    assert row == (4,)


@pytest.mark.parametrize(
    "statement, error",
    [
        ("UPDATE firms SET balance_cents = -1", psycopg.errors.CheckViolation),
        ("UPDATE firms SET uuid = upper(uuid)", psycopg.errors.CheckViolation),
        ("UPDATE firms SET uuid = (SELECT uuid FROM firms WHERE id=1) WHERE id=2",
         psycopg.errors.UniqueViolation),
        ("INSERT INTO payments VALUES (DEFAULT,1,1,1,'')", psycopg.errors.CheckViolation),
        ("INSERT INTO payments VALUES (DEFAULT,1,2,0,'')", psycopg.errors.CheckViolation),
        ("INSERT INTO payments VALUES (DEFAULT,1,2,NULL,'')", psycopg.errors.NotNullViolation),
        ("INSERT INTO payments VALUES (DEFAULT,1,9,1,'')", psycopg.errors.ForeignKeyViolation),
    ],
)
def test_database_constraints(db, statement, error):
    with pytest.raises(error):
        db.execute(statement)
