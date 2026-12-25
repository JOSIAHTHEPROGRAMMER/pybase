"""A commit that fails or is interrupted must leave no partial changes."""
import pytest
from core.database import Database
from core.table import Table
from storage import journal


def make(folder):
    db = Database(str(folder))
    db.create_table("t", [("id", "int")]).insert([1])
    return db


def test_interrupted_commit_is_undone_on_startup(tmp_path):
    db = make(tmp_path)
    journal.start(db)
    db.tables["t"].insert([2])  # the program "dies" before finish()
    assert Database(str(tmp_path)).tables["t"].rows == [[1]]
    assert not (tmp_path / journal.FOLDER).exists()


def test_error_while_applying_is_undone(tmp_path, monkeypatch):
    db = make(tmp_path)
    db.begin_transaction()
    for value in (2, 3):
        db.current_transaction.add("insert", "t", row=[value])
    real_insert = Table.insert

    def failing(self, row, db=None):
        if row == [3] and self.folder == str(tmp_path):  # the real table
            raise OSError("disk full")
        return real_insert(self, row, db=db)

    monkeypatch.setattr(Table, "insert", failing)
    with pytest.raises(OSError):
        db.commit_transaction()
    assert db.tables["t"].rows == [[1]]
    assert Database(str(tmp_path)).tables["t"].rows == [[1]]