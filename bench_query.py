"""Time common queries. Usage: python bench_query.py"""
import tempfile
import time

from core.database import Database
from query.dispatch import _select_rows_and_columns

SIZE = 5_000


def timed(label, work):
    start = time.perf_counter()
    work()
    print(f"{label:<28}{time.perf_counter() - start:8.3f}s")


with tempfile.TemporaryDirectory() as folder:
    db = Database(folder)
    emp = db.create_table("emp", [("id", "int"), ("dept", "int"), ("pay", "int")])
    emp.set_primary_key("id")
    dept = db.create_table("dept", [("id", "int"), ("name", "text")])

    def load():
        with emp.bulk():
            for i in range(SIZE):
                emp.insert([i, i % 100, i], db=db)

    timed(f"insert {SIZE} with key", load)
    for i in range(100):
        dept.insert([i, f"d{i}"])
    emp.create_index("pay")
    q = lambda sql: _select_rows_and_columns(sql, db)
    timed("join", lambda: q("SELECT emp.id, dept.name FROM emp JOIN dept ON emp.dept = dept.id"))
    timed("range filter x100", lambda: [q("SELECT id FROM emp WHERE pay > 4990") for _ in range(100)])
    timed("correlated subquery", lambda: q(
        "SELECT id FROM emp AS a WHERE pay = (SELECT MAX(pay) FROM emp AS b "
        "WHERE b.dept = a.dept) AND id > 4000"))