import pytest
from query.sql_parser import _detect_set_operator, parse_select


def test_keywords_inside_strings():
    result = parse_select(
        "SELECT id FROM t WHERE a = 'order by limit' ORDER BY id LIMIT 2")
    assert result[2][0]["value"] == "order by limit"
    assert result[3:5] == ([("id", "ASC")], 2)
    assert _detect_set_operator("SELECT a FROM t WHERE a = 'x union y'") is None


def test_clauses_on_separate_lines_and_plain_join():
    result = parse_select(
        "SELECT e.id\nFROM emp e\nJOIN dept AS d ON e.d=d.id\nWHERE e.id>1")
    assert result[8]["join_type"] == "INNER"
    assert (result[8]["left_alias"], result[8]["right_alias"]) == ("e", "d")


@pytest.mark.parametrize("sql", [
    "SELECT id FROM t LIMIT 1 WHERE id = 1",
    "SELECT id, FROM t",
    "SELECT id FROM t ORDER BY",
    "SELECT id FROM a JOIN b ON a.x = b.x AND a.y = b.y",
])
def test_bad_input_is_an_error(sql):
    with pytest.raises(ValueError):
        parse_select(sql)