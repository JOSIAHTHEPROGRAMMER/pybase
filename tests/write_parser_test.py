import pytest
from query.sql_parser import parse_delete, parse_insert, parse_update


def test_keywords_and_punctuation_inside_strings():
    assert parse_insert("INSERT INTO t VALUES (1, 'a), WHERE b', 'it''s')") == (
        "t", [1, "a), WHERE b", "it's"])
    table, assignments, where = parse_update(
        "UPDATE t SET note = 'go WHERE, x=1' WHERE id = 1")
    assert assignments == [("note", "go WHERE, x=1")]
    assert where[0]["column"] == "id"


def test_update_arithmetic_without_spaces():
    _, assignments, _ = parse_update("UPDATE t SET pay=pay+5, n=2*3 WHERE id=1")
    assert assignments == [
        ("pay", {"type": "arithmetic", "op": "+", "operand": 5}), ("n", 6)]


@pytest.mark.parametrize("parse, sql", [
    (parse_insert, "INSERT INTO t VALUES (1), (2)"),
    (parse_insert, "INSERT INTO t VALUES (1,)"),
    (parse_update, "UPDATE t SET a = 1"),
    (parse_update, "UPDATE t SET a = 1 / 0 WHERE id = 1"),
    (parse_delete, "DELETE FROM t"),
])
def test_bad_input_is_an_error(parse, sql):
    with pytest.raises(ValueError):
        parse(sql)