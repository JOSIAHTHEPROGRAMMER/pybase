import pytest

from core.database import Database
from query.dispatch import execute_statement


def run(db, *statements):
    messages = []
    for statement in statements:
        execute_statement(
            statement, db,
            on_result=lambda columns, rows, message: messages.append(message),
            confirm=lambda *args: True,
        )
    return messages


def rows(db, table):
    return [list(row) for row in db.tables[table].rows]


def shop(rule=""):
    db = Database()
    run(db,
        "CREATE TABLE customers (id int PRIMARY KEY, name string)",
        f"CREATE TABLE orders (id int PRIMARY KEY, customer_id int REFERENCES customers(id) {rule})",
        "INSERT INTO customers VALUES (1, 'Asha')",
        "INSERT INTO customers VALUES (2, 'Marcus')",
        "INSERT INTO orders VALUES (10, 2)")
    return db


@pytest.mark.parametrize("statement", [
    "DELETE FROM customers WHERE id = 2",
    "UPDATE customers SET id = 3 WHERE id = 2",
    "TRUNCATE TABLE customers",
    "DROP TABLE customers",
])
def test_referenced_parent_is_protected(statement):
    db = shop()
    message = run(db, statement)[-1]
    assert message.startswith("Error")
    assert rows(db, "customers") == [[1, "Asha"], [2, "Marcus"]]
    assert rows(db, "orders") == [[10, 2]]


def test_unreferenced_parent_can_be_deleted():
    db = shop()
    run(db, "DELETE FROM customers WHERE id = 1")
    assert rows(db, "customers") == [[2, "Marcus"]]


def test_cascade_delete_still_works():
    db = shop("ON DELETE CASCADE")
    run(db, "DELETE FROM customers WHERE id = 2")
    assert rows(db, "orders") == []


def test_restriction_below_a_cascade_blocks_the_whole_delete():
    db = shop("ON DELETE CASCADE")
    run(db,
        "CREATE TABLE refunds (id int PRIMARY KEY, order_id int REFERENCES orders(id))",
        "INSERT INTO refunds VALUES (100, 10)")
    message = run(db, "DELETE FROM customers WHERE id = 2")[-1]
    assert message.startswith("Error")
    assert len(rows(db, "customers")) == 2
    assert rows(db, "orders") == [[10, 2]]


def test_cascade_update_reaches_rows_that_are_not_first():
    db = shop("ON UPDATE CASCADE")
    run(db, "UPDATE customers SET id = 3 WHERE id = 2")
    assert rows(db, "orders") == [[10, 3]]


def test_blocked_delete_in_transaction_applies_nothing():
    db = shop()
    messages = run(db, "BEGIN", "DELETE FROM customers WHERE id = 2", "COMMIT")
    assert messages[-1].startswith("Error")
    assert len(rows(db, "customers")) == 2


@pytest.mark.parametrize("rename", [
    "RENAME TABLE customers TO clients",
    "ALTER TABLE customers RENAME COLUMN id TO customer_no",
])
def test_protection_survives_a_rename(rename):
    db = shop()
    run(db, rename)
    table = "clients" if "clients" in rename else "customers"
    column = "customer_no" if "customer_no" in rename else "id"
    assert run(db, f"DELETE FROM {table} WHERE {column} = 2")[-1].startswith("Error")
    assert not run(db, "INSERT INTO orders VALUES (11, 1)")[-1].startswith("Error")
    assert run(Database(), f"DELETE FROM {table} WHERE {column} = 1")[-1].startswith("Error")


def test_referenced_column_cannot_be_dropped():
    db = Database()
    run(db,
        "CREATE TABLE p (id int PRIMARY KEY, code int UNIQUE)",
        "CREATE TABLE c (id int PRIMARY KEY, p_code int REFERENCES p(code))")
    assert run(db, "ALTER TABLE p DROP COLUMN code")[-1].startswith("Error")
