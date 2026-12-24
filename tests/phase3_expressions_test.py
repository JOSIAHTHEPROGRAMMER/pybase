"""Phase 3: expressions, functions, CASE and OFFSET, compared with SQLite."""
import sqlite3
from datetime import date

import pytest
from core.database import Database
from query.dispatch import _select_rows_and_columns, execute_statement

ROWS = [(1, "Ann", 1, 100), (2, "bob", 1, 200), (3, "Cy", 2, None), (4, None, 2, 50)]

QUERIES = [
    "SELECT id, pay * 2 + 1 AS x FROM e",
    "SELECT (pay + dept) * 2, pay / 3, -pay % 7, pay / 0 FROM e",
    "SELECT UPPER(name), LOWER(name), LENGTH(name), SUBSTR(name, 2, 2) FROM e",
    "SELECT name || '-Hi', COALESCE(pay, 0), NULLIF(dept, 1), ABS(0 - pay) FROM e",
    "SELECT CASE WHEN pay > 150 THEN 'High' WHEN pay IS NULL THEN 'None' "
    "ELSE 'Low' END AS band FROM e",
    "SELECT id FROM e WHERE UPPER(name) = 'BOB' OR (pay + 1) * 2 > 300",
    "SELECT id FROM e WHERE pay > 50 + 10",
    "SELECT id FROM e WHERE COALESCE(pay, 0) BETWEEN 0 AND 60",
    "SELECT id FROM e ORDER BY COALESCE(pay, 0) DESC",
    "SELECT id FROM e ORDER BY id LIMIT 2 OFFSET 1",
    "SELECT id, pay * 2 AS double_pay FROM e WHERE pay IS NOT NULL ORDER BY double_pay, id",
]


@pytest.fixture
def engines(tmp_path):
    db = Database(str(tmp_path / "db"))
    lite = sqlite3.connect(":memory:")
    table = db.create_table(
        "e", [("id", "int"), ("name", "text"), ("dept", "int"), ("pay", "int")])
    lite.execute("CREATE TABLE e (id int, name text, dept int, pay int)")
    for row in ROWS:
        table.insert(list(row), db=db)
        lite.execute("INSERT INTO e VALUES (?,?,?,?)", row)
    return db, lite


def run(db, sql):
    nothing = lambda *a: None
    return execute_statement(
        sql, db, on_result=nothing, confirm=lambda *a: True,
        on_schema_change=nothing, on_transaction_change=nothing,
        on_explain=nothing)


@pytest.mark.parametrize("sql", QUERIES)
def test_matches_sqlite(engines, sql):
    db, lite = engines
    ours, _ = _select_rows_and_columns(sql, db)
    theirs = [list(r) for r in lite.execute(sql)]
    if "ORDER BY" not in sql:
        ours, theirs = sorted(ours, key=repr), sorted(theirs, key=repr)
    assert ours == theirs


def test_update_from_other_columns(engines):
    db, _ = engines
    assert run(db, "UPDATE e SET pay = dept * 10, name = UPPER(name) WHERE id = 1")
    assert db.tables["e"].rows[0] == [1, "ANN", 1, 10]
    assert run(db, "UPDATE e SET pay = dept WHERE id = 2")
    assert db.tables["e"].rows[1][3] == 1


def test_date_functions(tmp_path):
    db = Database(str(tmp_path))
    db.create_table("d", [("day_", "date")]).insert([date(2026, 1, 31)])
    rows, _ = _select_rows_and_columns(
        "SELECT YEAR(day_), MONTH(day_), DATE_ADD(day_, 1), "
        "DATE_DIFF(day_, '2026-01-01') FROM d", db)
    assert rows == [[2026, 1, date(2026, 2, 1), 30]]


@pytest.mark.parametrize("sql", [
    "SELECT NOPE(id) FROM e",
    "SELECT CASE WHEN id = 1 THEN 2 FROM e",
    "SELECT COALESCE(SUM(pay), 0) FROM e",
])
def test_clear_errors(engines, sql):
    with pytest.raises(ValueError):
        _select_rows_and_columns(sql, engines[0])


def test_computed_updates_commit_inside_a_transaction(engines):
    db, _ = engines
    for sql in ("BEGIN", "UPDATE e SET pay = id * 1000 WHERE id = 3",
                "UPDATE e SET pay = pay + 1 WHERE id = 1", "COMMIT"):
        assert run(db, sql)
    assert [r[3] for r in db.tables["e"].rows] == [101, 200, 3000, 50]