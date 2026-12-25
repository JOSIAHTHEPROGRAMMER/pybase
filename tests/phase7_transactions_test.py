"""Phase 7: read your own writes, all-or-nothing commits, isolated sessions."""
import pytest
from core.database import Database
from query.dispatch import _select_rows_and_columns, execute_statement


def run(db, sql):
    nothing = lambda *a: None
    return execute_statement(
        sql, db, on_result=nothing, confirm=lambda *a: True,
        on_schema_change=nothing, on_transaction_change=nothing,
        on_explain=nothing)


def read(db):
    return sorted(_select_rows_and_columns("SELECT id, n FROM t", db)[0])


@pytest.fixture
def db(tmp_path):
    db = Database(str(tmp_path))
    run(db, "CREATE TABLE t (id int PRIMARY KEY, n int)")
    run(db, "INSERT INTO t VALUES (1, 10)")
    return db


def test_own_changes_visible_only_to_their_session(db):
    other = db.session()
    for sql in ("BEGIN", "INSERT INTO t VALUES (2, 20)",
                "UPDATE t SET n = n + 1 WHERE id = 2",
                "DELETE FROM t WHERE id = 1"):
        assert run(db, sql)
    assert read(db) == [[2, 21]]
    assert read(other) == [[1, 10]]
    assert run(db, "COMMIT")
    assert read(other) == [[2, 21]]


def test_rollback_to_savepoint_is_reflected_in_reads(db):
    for sql in ("BEGIN", "INSERT INTO t VALUES (2, 20)", "SAVEPOINT s",
                "INSERT INTO t VALUES (3, 30)"):
        run(db, sql)
    assert len(read(db)) == 3
    run(db, "ROLLBACK TO SAVEPOINT s")
    assert len(read(db)) == 2
    run(db, "ROLLBACK")
    assert read(db) == [[1, 10]]


def test_failed_commit_applies_nothing(db, tmp_path):
    for sql in ("BEGIN", "INSERT INTO t VALUES (2, 20)",
                "INSERT INTO t VALUES (2, 99)"):
        run(db, sql)
    run(db, "COMMIT")
    assert read(Database(str(tmp_path))) == [[1, 10]]
    assert not db.in_transaction()


def test_first_committer_wins(db):
    other = db.session()
    for session, amount in ((db, 1), (other, 100)):
        run(session, "BEGIN")
        run(session, f"UPDATE t SET n = n + {amount} WHERE id = 1")
    assert run(db, "COMMIT")
    run(other, "COMMIT")
    assert read(db) == [[1, 11]]
    assert not other.in_transaction()


def test_update_and_delete_accept_subqueries(db):
    run(db, "INSERT INTO t VALUES (2, 20)")
    assert run(db, "UPDATE t SET n = 0 WHERE id IN (SELECT id FROM t WHERE n > 15)")
    assert read(db) == [[1, 10], [2, 0]]
    assert run(db, "DELETE FROM t WHERE id IN (SELECT id FROM t WHERE n = 0)")
    assert read(db) == [[1, 10]]