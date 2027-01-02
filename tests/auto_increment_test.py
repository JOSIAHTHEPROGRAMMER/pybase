from core.database import Database
from query.dispatch import execute_statement


def test_counter_moves_past_typed_and_updated_ids(tmp_path):
    db = Database(str(tmp_path))

    def run(sql):
        assert execute_statement(sql, db, lambda *a: None), sql

    run("CREATE TABLE t (id int PRIMARY KEY AUTO_INCREMENT, name string)")
    run("INSERT INTO t VALUES (5, 'a')")
    run("INSERT INTO t VALUES (NULL, 'b')")      # 6
    run("UPDATE t SET id = 20 WHERE name = 'b'")
    run("DELETE FROM t WHERE id = 20")           # 20 must not come back
    db = Database(str(tmp_path))                 # counter survives a restart
    run("INSERT INTO t VALUES (NULL, 'c')")

    assert sorted(row[0] for row in db.tables["t"].rows) == [5, 21]
