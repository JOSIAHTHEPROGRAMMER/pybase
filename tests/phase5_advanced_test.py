"""Phase 5: window functions and recursive WITH, compared with SQLite."""
import sqlite3

import pytest
from core.database import Database
from query.dispatch import _select_rows_and_columns

ROWS = [(1, "a", 100, None), (2, "a", 200, 1), (3, "a", 200, 1),
        (4, "b", 50, 2), (5, "b", 70, 4)]

QUERIES = [
    "SELECT id, ROW_NUMBER() OVER (PARTITION BY team ORDER BY pay DESC, id) FROM e",
    "SELECT id, RANK() OVER (ORDER BY pay), DENSE_RANK() OVER (ORDER BY pay) FROM e",
    "SELECT id, SUM(pay) OVER (PARTITION BY team ORDER BY pay) AS running FROM e",
    "SELECT id, AVG(pay) OVER (PARTITION BY team), COUNT(*) OVER () FROM e",
    "SELECT id, pay - LAG(pay, 1, 0) OVER (ORDER BY id), "
    "LEAD(pay) OVER (ORDER BY id) FROM e",
    "SELECT team, SUM(pay), RANK() OVER (ORDER BY SUM(pay) DESC) FROM e GROUP BY team",
    "SELECT id FROM (SELECT id, ROW_NUMBER() OVER (PARTITION BY team "
    "ORDER BY pay DESC, id) AS n FROM e) AS s WHERE n = 1",
    "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 5) "
    "SELECT x FROM n",
    "WITH RECURSIVE tree(id, depth) AS (SELECT id, 0 FROM e WHERE boss IS NULL "
    "UNION ALL SELECT e.id, tree.depth + 1 FROM e JOIN tree ON e.boss = tree.id) "
    "SELECT id, depth FROM tree",
]


@pytest.fixture
def engines(tmp_path):
    db = Database(str(tmp_path))
    lite = sqlite3.connect(":memory:")
    table = db.create_table(
        "e", [("id", "int"), ("team", "text"), ("pay", "int"), ("boss", "int")])
    lite.execute("CREATE TABLE e (id int, team text, pay int, boss int)")
    for row in ROWS:
        table.insert(list(row), db=db)
        lite.execute("INSERT INTO e VALUES (?,?,?,?)", row)
    return db, lite


@pytest.mark.parametrize("sql", QUERIES)
def test_matches_sqlite(engines, sql):
    db, lite = engines
    ours, _ = _select_rows_and_columns(sql, db)
    theirs = [list(r) for r in lite.execute(sql)]
    assert sorted(ours, key=repr) == sorted(theirs, key=repr)


@pytest.mark.parametrize("sql", [
    "SELECT id FROM e WHERE ROW_NUMBER() OVER (ORDER BY id) = 1",
    "SELECT RANK() FROM e",
    "SELECT SUM(pay) OVER (ORDER BY id ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) FROM e",
    "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x FROM n) SELECT x FROM n",
])
def test_clear_errors(engines, sql):
    with pytest.raises(ValueError):
        _select_rows_and_columns(sql, engines[0])