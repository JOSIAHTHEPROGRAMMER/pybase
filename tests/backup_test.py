import zipfile

import pytest
from core.database import Database
from query.backup import backup, restore
from query.dispatch import execute_statement


def run(db, sql):
    nothing = lambda *args: None
    assert execute_statement(
        sql, db, on_result=nothing, confirm=lambda *a: True,
        on_schema_change=nothing, on_transaction_change=nothing,
        on_explain=nothing), sql


def sample(folder):
    db = Database(str(folder))
    for sql in (
        "CREATE TABLE dept (id int PRIMARY KEY, name string)",
        "CREATE TABLE emp (id int PRIMARY KEY AUTO_INCREMENT, "
        "dept_id int REFERENCES dept(id), pay int CHECK (pay > 0))",
        "CREATE INDEX ON emp (pay)",
        "CREATE HASH INDEX ON emp (dept_id)",
        "CREATE VIEW rich AS SELECT id FROM emp WHERE pay > 5",
        "CREATE TYPE addr AS (city varchar(20))",
        "CREATE PROCEDURE add_dept(n int) AS BEGIN "
        "INSERT INTO dept VALUES (n, 'x'); END",
        "INSERT INTO dept VALUES (1, 'Eng')",
        "INSERT INTO emp VALUES (NULL, 1, 10)",
    ):
        run(db, sql)
    return db


def state(db):
    tables = {
        name: (t.columns, t.rows, t.primary_key, t.unique_columns,
               t.foreign_keys, t.check_constraints, t.auto_increment,
               set(t.index_manager.indexes), set(t.index_manager.hash_indexes))
        for name, t in db.tables.items()
    }
    return tables, db.views, db.custom_types, db.procedures


def test_round_trip(tmp_path):
    source = sample(tmp_path / "a")
    _, path = backup(source, str(tmp_path / "b.zip"))
    target = Database(str(tmp_path / "c"))
    run(target, "CREATE TABLE junk (id int)")
    (tmp_path / "c" / "history.json").write_text("[]")
    assert restore(target, path) == 2
    assert state(target) == state(Database(str(tmp_path / "a")))
    assert (tmp_path / "c" / "history.json").exists()
    run(target, "CALL add_dept(2)")
    with pytest.raises(ValueError):
        target.tables["dept"].insert([1, "dup"], db=target)


def test_damaged_backup_changes_nothing(tmp_path):
    db = sample(tmp_path / "a")
    _, path = backup(db, str(tmp_path / "b.zip"))
    bad = str(tmp_path / "bad.zip")
    with zipfile.ZipFile(path) as old, zipfile.ZipFile(bad, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            new.writestr(name, data + b"x" if name == "emp.db" else data)
    before = state(Database(str(tmp_path / "a")))
    with pytest.raises(ValueError):
        restore(db, bad)
    assert state(Database(str(tmp_path / "a"))) == before