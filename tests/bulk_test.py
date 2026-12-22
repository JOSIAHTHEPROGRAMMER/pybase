import pytest
from core.database import Database


def test_batch_persists_and_rolls_back(tmp_path):
    db = Database(str(tmp_path))
    table = db.create_table("t", [("id", "int"), ("body", "text")])
    with table.pager.batch():
        for i in range(300):
            table.insert([i, "x" * (9000 if i == 5 else 20)])
    assert len(Database(str(tmp_path)).tables["t"].rows) == 300

    with pytest.raises(RuntimeError):
        with table.pager.batch():
            table.insert([999, "lost"])
            raise RuntimeError("boom")
    assert len(Database(str(tmp_path)).tables["t"].rows) == 300