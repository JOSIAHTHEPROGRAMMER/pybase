"""Split a SELECT statement into its clauses using tokens, not text search."""
import re

from query.where_parser import tokenize

JOINS = {
    ("JOIN",): "INNER", ("INNER", "JOIN"): "INNER",
    ("LEFT", "JOIN"): "LEFT", ("LEFT", "OUTER", "JOIN"): "LEFT",
    ("RIGHT", "JOIN"): "RIGHT", ("RIGHT", "OUTER", "JOIN"): "RIGHT",
    ("FULL", "JOIN"): "FULL", ("FULL", "OUTER", "JOIN"): "FULL",
    ("CROSS", "JOIN"): "CROSS",
}
CLAUSES = [("FROM",), ("WHERE",), ("GROUP", "BY"), ("HAVING",),
           ("ORDER", "BY"), ("LIMIT",)]


def _top_level(tokens):
    """Yield (position, WORD) for words outside brackets."""
    depth = 0
    for i, (kind, text, _, _) in enumerate(tokens):
        if text in "()" and kind == "op":
            depth += 1 if text == "(" else -1
        elif depth == 0 and kind == "word":
            yield i, text.upper()


def _words(tokens, i, n):
    return tuple(t[1].upper() for t in tokens[i:i + n])


def _text(sql, tokens):
    """The original source behind a run of tokens."""
    return sql[tokens[0][2]:tokens[-1][3]] if tokens else ""


def _lowered(sql, tokens):
    """Source text with everything except quoted strings lowercased."""
    text = _text(sql, tokens)
    return "".join(
        part if part[:1] in "'\"" else part.lower()
        for part in re.split(r"""('(?:[^']|'')*'|"(?:[^"]|"")*")""", text))


def split_offset(sql):
    """Return (sql_without_offset, offset)."""
    sql = sql.strip().rstrip(";")
    tokens = tokenize(sql)
    for i, word in _top_level(tokens):
        if word == "OFFSET" and i == len(tokens) - 2 and tokens[-1][1].isdigit():
            return sql[:tokens[i][2]].strip(), int(tokens[-1][1])
    return sql, 0


def _split_commas(tokens):
    parts, depth = [[]], 0
    for token in tokens:
        if token[1] in ("(", ")"):
            depth += 1 if token[1] == "(" else -1
        if token[1] == "," and depth == 0:
            parts.append([])
        else:
            parts[-1].append(token)
    if not all(parts):
        raise ValueError("Missing an item next to a comma.")
    return parts


def find_set_operator(sql):
    """Return (operator, left_sql, right_sql), or None."""
    tokens = tokenize(sql)
    words = list(_top_level(tokens))
    for operator in ("UNION ALL", "UNION", "INTERSECT", "EXCEPT"):
        parts = tuple(operator.split())
        for i, _ in words:
            if _words(tokens, i, len(parts)) == parts:
                end = i + len(parts)
                return (operator, _text(sql, tokens[:i]),
                        _text(sql, tokens[end:]))
    return None


def _table_ref(tokens):
    """'name', 'name alias' or 'name AS alias'."""
    words = [t[1] for t in tokens]
    if len(words) == 3 and words[1].upper() == "AS":
        words.pop(1)
    if not 1 <= len(words) <= 2 or any(t[0] != "word" for t in tokens):
        raise ValueError("Expected a table name after FROM or JOIN.")
    return words[0], words[1].lower() if len(words) == 2 else None


def _parse_from(sql, tokens):
    """Return (table_name, join_dict_or_None)."""
    found = []
    i = 0
    while i < len(tokens):
        for length in (3, 2, 1):
            kind = JOINS.get(_words(tokens, i, length))
            if kind:
                found.append((i, length, kind))
                i += length - 1
                break
        i += 1

    if not found:
        return _table_ref(tokens)[0], None
    if len(found) > 1:
        raise ValueError("Only one JOIN per query is supported for now.")

    start, length, kind = found[0]
    left, left_alias = _table_ref(tokens[:start])
    rest = tokens[start + length:]
    on = next((n for n, t in enumerate(rest) if t[1].upper() == "ON"), None)
    if (on is None) != (kind == "CROSS"):
        raise ValueError("CROSS JOIN takes no ON; other joins require it.")
    right, right_alias = _table_ref(rest if on is None else rest[:on])

    on_left = on_right = None
    if on is not None:
        condition = rest[on + 1:]
        if (len(condition) != 3 or condition[1][1] != "="
                or condition[0][0] != "word" or condition[2][0] != "word"):
            raise ValueError("ON supports one column = column condition.")
        on_left, on_right = condition[0][1].lower(), condition[2][1].lower()

    return left.lower(), {
        "join_type": kind, "left_table": left.lower(),
        "right_table": right.lower(), "left_alias": left_alias,
        "right_alias": right_alias, "on_left": on_left, "on_right": on_right,
    }


def parse_select_statement(sql, parse_conditions):
    sql = sql.strip().rstrip(";")
    tokens = tokenize(sql)
    if not tokens or tokens[0][1].upper() != "SELECT":
        raise ValueError("Expected SELECT.")

    marks = []  # (clause, keyword_position, body_start)
    for i, word in _top_level(tokens):
        for clause in CLAUSES:
            if _words(tokens, i, len(clause)) == clause:
                marks.append((" ".join(clause), i, i + len(clause)))
        if word == "OFFSET" and tokens[i + 1:i + 2] and tokens[i + 1][0] == "number":
            raise ValueError("OFFSET is not supported yet.")

    order = [" ".join(c) for c in CLAUSES]
    seen = [order.index(m[0]) for m in marks]
    if not marks or marks[0][0] != "FROM":
        raise ValueError("SELECT needs a FROM clause.")
    if seen != sorted(set(seen)):
        raise ValueError("Clauses are repeated or out of order: use WHERE, "
                         "GROUP BY, HAVING, ORDER BY, LIMIT.")

    body = {}
    ends = [m[1] for m in marks[1:]] + [len(tokens)]
    for (name, _, start), end in zip(marks, ends):
        if start == end:
            raise ValueError(f"{name} is missing what follows it.")
        body[name] = tokens[start:end]
    if "HAVING" in body and "GROUP BY" not in body:
        raise ValueError("HAVING needs GROUP BY.")

    columns = tokens[1:marks[0][1]]
    distinct = bool(columns) and columns[0][1].upper() == "DISTINCT"
    columns = columns[1:] if distinct else columns
    if not columns:
        raise ValueError("SELECT needs at least one column.")
    if re.search(r"(?i)\(\s*SELECT\b|\bOVER\s*\(", _text(sql, columns)):
        raise ValueError("Subqueries and window functions in SELECT "
                         "are not supported yet.")

    selected, aliases = [], {}
    for item in _split_commas(columns):
        alias = None
        if len(item) > 2 and item[-2][1].upper() == "AS":
            alias, item = item[-1][1].lower(), item[:-2]
        name = _lowered(sql, item)
        selected.append(name)
        if alias:
            aliases[name] = alias

    if body["FROM"][0][1] == "(":
        raise ValueError("Subqueries in FROM are not supported yet.")
    table, join = _parse_from(sql, body["FROM"])

    where = parse_conditions(_text(sql, body["WHERE"])) if "WHERE" in body else []
    having = parse_conditions(_text(sql, body["HAVING"])) if "HAVING" in body else []
    group_by = [_text(sql, p).lower()
                for p in _split_commas(body["GROUP BY"])] if "GROUP BY" in body else []

    order_by = []
    for item in _split_commas(body["ORDER BY"]) if "ORDER BY" in body else []:
        direction = "ASC"
        if len(item) > 1 and item[-1][1].upper() in ("ASC", "DESC"):
            direction, item = item[-1][1].upper(), item[:-1]
        column = _lowered(sql, item)
        column = next((real for real, a in aliases.items() if a == column), column)
        order_by.append((column, direction))

    limit = None
    if "LIMIT" in body:
        if len(body["LIMIT"]) != 1 or not body["LIMIT"][0][1].isdigit():
            raise ValueError("LIMIT needs one whole number.")
        limit = int(body["LIMIT"][0][1])

    return (table, selected, where, order_by, limit, distinct,
            group_by, having, join, aliases)