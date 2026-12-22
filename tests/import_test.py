import json

import pytest
from core.database import Database
from query.importer import import_file, import_tables, load_file


def test_json_with_two_tables(tmp_path):
    path = tmp_path / "shop.json"
    path.write_text(json.dumps({"users": [{"id": 1}], "orders": [{"id": 2}]}))
    db = Database(str(tmp_path / "data"))
    results, errors = import_tables(db, load_file(path))
    assert results == [("users", 1), ("orders", 1)] and not errors


def test_csv_type_override_keeps_text(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("price\n1.50\n")
    db = Database(str(tmp_path / "data"))
    plan = load_file(path)[0]
    plan["types"] = ["text"]
    import_tables(db, [plan])
    assert db.tables["a"].rows == [["1.50"]]


def test_failed_append_changes_nothing(tmp_path):
    db = Database(str(tmp_path / "data"))
    db.create_table("t", [("id", "int")])
    db.tables["t"].insert([1])
    path = tmp_path / "t.csv"
    path.write_text("id\n2\noops\n")
    with pytest.raises(ValueError):
        import_file(db, path)
    assert db.tables["t"].rows == [[1]]
    assert Database(str(tmp_path / "data")).tables["t"].rows == [[1]]


def test_primary_key_is_enforced_and_persists(tmp_path):
    path = tmp_path / "p.csv"
    path.write_text("id,n\n1,a\n2,b\n")
    db = Database(str(tmp_path / "data"))
    plan = load_file(path)[0]
    plan["primary_key"] = "id"
    import_tables(db, [plan])
    reloaded = Database(str(tmp_path / "data")).tables["p"]
    with pytest.raises(ValueError):
        reloaded.insert([1, "different"])


def test_repeated_key_is_refused(tmp_path):
    path = tmp_path / "p.csv"
    path.write_text("id,n\n1,a\n1,b\n")
    db = Database(str(tmp_path / "data"))
    plan = load_file(path)[0]
    plan["primary_key"] = "id"
    with pytest.raises(ValueError):
        import_tables(db, [plan])
    assert "p" not in db.tables