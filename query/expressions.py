"""Value expressions: maths, CASE and functions. Nodes are plain tuples."""
import math
from datetime import date, datetime, timedelta
from decimal import Decimal


def _substr(text, start, length=None):
    begin = max(start - 1, 0)  # SQL positions start at 1
    return text[begin:] if length is None else text[begin:begin + length]


# Each returns NULL if any argument is NULL
FUNCTIONS = {
    "upper": str.upper, "lower": str.lower, "trim": str.strip,
    "length": len, "substr": _substr, "replace": str.replace,
    "abs": abs, "round": lambda v, places=0: round(v, places),
    "year": lambda d: d.year, "month": lambda d: d.month,
    "day": lambda d: d.day,
    "date_add": lambda d, days: d + timedelta(days=days),
    "date_diff": lambda a, b: (a - b).days,
}


def _arithmetic(op, a, b):
    if a is None or b is None:
        return None
    if op == "||":
        return f"{a}{b}"
    if isinstance(a, Decimal) and isinstance(b, float):
        b = Decimal(str(b))
    if isinstance(b, Decimal) and isinstance(a, float):
        a = Decimal(str(a))
    if op in ("/", "%") and b == 0:
        return None
    whole = isinstance(a, int) and isinstance(b, int)
    if op == "/":
        if whole:  # integer division rounds toward zero
            quotient = abs(a) // abs(b)
            return quotient if (a < 0) == (b < 0) else -quotient
        return a / b
    if op == "%":
        if whole:
            return int(math.fmod(a, b))
        return a % b
    return a + b if op == "+" else a - b if op == "-" else a * b


# Set by the query engine while a SELECT is running
run_subquery = None


def subquery_result(sql, row, index):
    if run_subquery is None:
        raise ValueError("This kind of subquery only works inside SELECT.")
    return run_subquery(sql, row, index)


def value(node, row, index):
    """Evaluate an expression node against one row."""
    from query.expression import Expression

    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "col":
        position = Expression._find(node[1], index)
        if position is None:
            if node[1] == "current_date":
                return date.today()
            raise ValueError(f"Column '{node[1]}' does not exist.")
        return row[position]
    if kind == "subquery":
        names, rows = subquery_result(node[1], row, index)
        if len(names) != 1 or len(rows) > 1:
            raise ValueError("A subquery used as a value must return one value.")
        return rows[0][0] if rows else None
    if kind == "neg":
        inner = value(node[1], row, index)
        return None if inner is None else -inner
    if kind == "bin":
        return _arithmetic(node[1], value(node[2], row, index),
                           value(node[3], row, index))
    if kind == "case":
        for condition, result in node[1]:
            if Expression.evaluate(condition, row, index):
                return value(result, row, index)
        return value(node[2], row, index)

    name, args = node[1], node[2]
    values = [value(a, row, index) for a in args]
    if name == "coalesce":
        return next((v for v in values if v is not None), None)
    if name == "nullif":
        return None if values[0] == values[1] else values[0]
    if None in values:
        return None
    try:
        return FUNCTIONS[name](*values)
    except (TypeError, AttributeError):
        raise ValueError(f"Wrong argument type or count for {name.upper()}().")


def has_column(node) -> bool:
    if node[0] == "col":
        return True
    if node[0] == "case":
        return True
    children = node[2] if node[0] == "func" else node[1:]
    return any(has_column(c) for c in children if isinstance(c, tuple))