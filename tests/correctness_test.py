"""Every query here must return the same rows as SQLite."""
import sqlite3

import pytest
from core.database import Database
from query.dispatch import _select_rows_and_columns

DEPTS = [(1, "Eng"), (2, "Ops"), (3, "HR")]
EMPS = [(1, 1, 100), (2, 1, 200), (3, 2, None), (4, None, 50)]

QUERIES = [
    "SELECT id FROM e WHERE pay > 100",
    "SELECT id FROM e WHERE pay != 100",
    "SELECT id FROM e WHERE NOT pay > 100",
    "SELECT id FROM e WHERE pay > 60 OR dept = 2",
    "SELECT id FROM e WHERE dept NOT IN (2)",
    "SELECT id FROM e WHERE pay NOT BETWEEN 60 AND 150",
    "SELECT id FROM e WHERE pay > dept",
    "SELECT id FROM e WHERE dept IN (SELECT id FROM d WHERE id IN "
    "(SELECT dept FROM e WHERE pay > 150))",
    "SELECT id FROM e WHERE EXISTS (SELECT id FROM d WHERE name = 'Ops')",
    "SELECT DISTINCT dept FROM e LIMIT 2",
    "SELECT COUNT(*), SUM(pay) FROM e WHERE pay > 999",
    "SELECT dept, COUNT(*) FROM e WHERE dept IS NOT NULL GROUP BY dept ORDER BY dept DESC LIMIT 2",
    "SELECT e.id, d.name FROM e INNER JOIN d ON e.dept = d.id WHERE pay > 100",
    "SELECT d.name, COUNT(*) FROM e INNER JOIN d ON e.dept = d.id GROUP BY d.name",
    "SELECT e.id, d.name FROM e LEFT JOIN d ON e.dept = d.id",
]

UNSUPPORTED = [
    "SELECT id FROM e WHERE pay > (SELECT AVG(pay) FROM e)",
    "SELECT id FROM e AS a WHERE EXISTS (SELECT id FROM d WHERE d.id = a.dept)",
    "SELECT id, (SELECT name FROM d) FROM e",
    "SELECT * FROM (SELECT id FROM e) AS s",
    "SELECT id FROM e ORDER BY id LIMIT 1 OFFSET 1",
]


@pytest.fixture
def engines(tmp_path):
    db = Database(str(tmp_path))
    lite = sqlite3.connect(":memory:")
    for name, columns, rows in (
        ("d", [("id", "int"), ("name", "text")], DEPTS),
        ("e", [("id", "int"), ("dept", "int"), ("pay", "int")], EMPS),
    ):
        table = db.create_table(name, columns)
        lite.execute(f"CREATE TABLE {name} ({', '.join(c for c, _ in columns)})")
        for row in rows:
            table.insert(list(row), db=db)
            lite.execute(f"INSERT INTO {name} VALUES ({','.join('?' * len(row))})", row)
    return db, lite


@pytest.mark.parametrize("sql", QUERIES)
def test_matches_sqlite(engines, sql):
    db, lite = engines
    ours, _ = _select_rows_and_columns(sql, db)
    theirs = [list(r) for r in lite.execute(sql)]
    assert sorted(map(repr, ours)) == sorted(map(repr, theirs))


@pytest.mark.parametrize("sql", UNSUPPORTED)
def test_unsupported_is_an_error_not_a_wrong_answer(engines, sql):
    with pytest.raises(ValueError):
        _select_rows_and_columns(sql, engines[0])


def test_filtering_a_view_is_not_silently_ignored(engines):
    db = engines[0]
    db.views["rich"] = "SELECT * FROM e WHERE pay > 100"
    assert len(_select_rows_and_columns("SELECT * FROM rich", db)[0]) == 1
    with pytest.raises(ValueError):
        _select_rows_and_columns("SELECT * FROM rich WHERE id = 99", db)