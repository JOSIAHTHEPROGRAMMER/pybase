import pytest
from query.sql_parser import parse_conditions


@pytest.mark.parametrize("clause, value", [
    ("name = '<x'", "<x"),
    ("name = 'a in (select)'", "a in (select)"),
    ("name='rock AND roll'", "rock AND roll"),
])
def test_keywords_and_symbols_inside_strings(clause, value):
    [condition] = parse_conditions(clause)
    assert (condition["column"], condition["value"]) == ("name", value)


def test_and_binds_tighter_than_or():
    [condition] = parse_conditions("a = 1 OR b = 2 AND c = 3")
    assert condition["type"] == "or" and condition["right"]["type"] == "and"


def test_brackets_and_newlines():
    conditions = parse_conditions("(a = 1 OR b = 2)\n\tAND c\nBETWEEN -5 AND 5")
    assert [c["type"] for c in conditions] == ["or", "between"]


@pytest.mark.parametrize("clause", [
    "a = ", "a = 1 b = 2", "(a = 1", "a = 1 + 2", "a == 1",
])
def test_bad_input_is_an_error(clause):
    with pytest.raises(ValueError):
        parse_conditions(clause)