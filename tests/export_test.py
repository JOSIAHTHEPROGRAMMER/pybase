import pytest
from core.database import Database
from query.exporter import WRITERS, export_database
from query.importer import import_tables, load_file


def _sample(folder):
    db = Database(str(folder))
    db.create_table("users", [("id", "int"), ("name", "text")])
    db.tables["users"].insert([1, "=1+1"])
    db.tables["users"].insert([2, None])
    db.create_table("empty", [("id", "int")])
    return db


@pytest.mark.parametrize("kind", ["JSON (*.json)", "Excel (*.xlsx)"])
def test_round_trip(tmp_path, kind):
    source = _sample(tmp_path / "a")
    _, path = export_database(source, str(tmp_path / "out"), kind)
    target = Database(str(tmp_path / "b"))
    import_tables(target, load_file(path))
    assert target.tables["users"].rows == source.tables["users"].rows


@pytest.mark.parametrize("kind", list(WRITERS))
def test_every_format_writes(tmp_path, kind):
    count, path = export_database(
        _sample(tmp_path / "a"), str(tmp_path / "out"), kind)
    assert count == 2 and (tmp_path / path).stat().st_size > 0


def test_query_result_formats(tmp_path):
    from query.exporter import RESULT_KINDS, export_result
    for kind in RESULT_KINDS:
        path = export_result(["id", "id"], [[1, 2]], str(tmp_path / "r"), kind)
        plan = load_file(path)[0]
        assert plan["columns"] == ["id", "id_2"] and len(plan["rows"]) == 1