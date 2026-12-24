"""Phase 4: composing queries and totals over expressions, against SQLite."""
import sqlite3

import pytest
from core.database import Database
from query.dispatch import _select_rows_and_columns, execute_statement

ROWS = [(1, "Ann", 1, 100), (2, "bob", 1, 200), (3, "Cy", 2, None), (4, None, 2, 50)]

QUERIES = [
    "SELECT SUM(pay * 2), SUM(pay) + COUNT(*), MAX(pay) - MIN(pay) FROM e",
    "SELECT dept, UPPER(MIN(name)), SUM(pay) * 2 AS t FROM e GROUP BY dept",
    "SELECT dept * 10, COUNT(*) FROM e GROUP BY dept * 10 HAVING SUM(pay) > 60",
    "SELECT id FROM e WHERE pay > (SELECT AVG(pay) FROM e)",
    "SELECT id, (SELECT COUNT(*) FROM e AS b WHERE b.dept = a.dept) FROM e AS a",
    "SELECT id FROM e AS a WHERE pay = (SELECT MAX(pay) FROM e AS b "
    "WHERE b.dept = a.dept)",
    "SELECT id FROM e AS a WHERE EXISTS (SELECT id FROM e AS b "
    "WHERE b.dept = a.dept AND b.pay > 150)",
    "SELECT s.dept, s.total FROM (SELECT dept, SUM(pay) AS total FROM e "
    "GROUP BY dept) AS s WHERE s.total > 60",
    "WITH rich AS (SELECT * FROM e WHERE pay > 60), ids AS (SELECT id FROM rich) "
    "SELECT * FROM ids",
    "SELECT a.id, b.id, c.id FROM e a JOIN e b ON a.id = b.id "
    "JOIN e c ON b.dept = c.dept",
    "SELECT id FROM e WHERE dept IN (SELECT dept FROM e WHERE pay > 150 "
    "UNION SELECT dept FROM e WHERE pay < 60)",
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
    assert sorted(ours, key=repr) == sorted(theirs, key=repr)


def test_create_table_as_and_insert_select(engines, tmp_path):
    db, _ = engines
    assert run(db, "CREATE TABLE copy AS SELECT id, pay * 2 AS doubled FROM e")
    assert db.tables["copy"].rows[0] == [1, 200]
    assert run(db, "INSERT INTO copy SELECT id + 10, pay FROM e")
    assert len(Database(str(tmp_path / "db")).tables["copy"].rows) == 8


def test_failures_change_nothing(engines):
    db, _ = engines
    run(db, "CREATE TABLE same AS SELECT dept FROM e")  # duplicate rows
    assert "same" not in db.tables
    run(db, "CREATE TABLE copy AS SELECT id FROM e")
    run(db, "INSERT INTO copy SELECT id FROM e")
    assert len(db.tables["copy"].rows) == 4


def test_filtering_and_joining_a_view(engines):
    db, _ = engines
    db.views["rich"] = "SELECT id, pay FROM e WHERE pay > 60"
    rows, _ = _select_rows_and_columns(
        "SELECT e.name FROM rich JOIN e ON rich.id = e.id WHERE rich.pay > 150", db)
    assert rows == [["bob"]]