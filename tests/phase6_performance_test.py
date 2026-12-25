"""Phase 6: the faster paths must return the same answers as the slow ones."""
import pytest
from core.database import Database
from query.dispatch import _select_rows_and_columns, execute_statement


@pytest.fixture
def db(tmp_path):
    db = Database(str(tmp_path))
    table = db.create_table("e", [("id", "int"), ("team", "int"), ("pay", "int")])
    table.set_primary_key("id")
    with table.bulk():
        for i in range(200):
            table.insert([i, i % 7, None if i % 11 == 0 else (i * 37) % 101], db=db)
    return db


@pytest.mark.parametrize("where", [
    "pay > 40", "pay >= 40 AND pay < 60", "pay = 37",
    "pay BETWEEN 10 AND 20", "pay < 5 AND team = 1",
])
def test_index_gives_the_same_rows_as_a_scan(db, where):
    sql = f"SELECT id FROM e WHERE {where}"
    scanned = sorted(_select_rows_and_columns(sql, db)[0])
    db.tables["e"].create_index("pay")
    assert sorted(_select_rows_and_columns(sql, db)[0]) == scanned


def test_bulk_load_still_rejects_duplicates(db):
    table = db.tables["e"]
    for row in ([1, 0, 0], [500, 0, 0]):
        with pytest.raises(ValueError):
            with table.bulk():
                table.insert(row, db=db)
                table.insert(row, db=db)


def test_correlated_results_depend_on_the_outer_row(db):
    sql = ("SELECT team, (SELECT COUNT(*) FROM e AS b WHERE b.team = a.team) "
           "FROM e AS a WHERE id < 14")
    rows, _ = _select_rows_and_columns(sql, db)
    assert rows == [[i % 7, 29 if i % 7 < 4 else 28] for i in range(14)]


def test_explain_analyze_reports_the_plan(db):
    seen, nothing = [], lambda *a: None
    execute_statement(
        "EXPLAIN ANALYZE SELECT a.id FROM e a JOIN e b ON a.id = b.id", db,
        on_result=nothing, confirm=nothing, on_schema_change=nothing,
        on_transaction_change=nothing, on_explain=seen.append)
    assert "hash join" in seen[0] and "rows returned: 200" in seen[0]