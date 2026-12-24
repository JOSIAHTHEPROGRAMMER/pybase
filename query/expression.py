import re

from query import expressions


class Expression:
    """
    Evaluates SQL WHERE clause conditions against a row.

    Supports:
        Comparison:  =, !=, <>, >, <, >=, <=, IN, BETWEEN, LIKE, IS NULL, IS NOT NULL
        Logical:     AND, OR, NOT
        Arithmetic:  +, -, *, /, % on numeric values
        Bitwise:     &, |, ^, ~, <<, >>

    A condition is a dict with structure:
        Simple:   {"type": "simple", "column": str, "op": str, "value": any}
        IN:       {"type": "in", "column": str, "values": list}
        BETWEEN:  {"type": "between", "column": str, "low": any, "high": any}
        IS NULL:  {"type": "is_null", "column": str, "negated": bool}
        LIKE:     {"type": "like", "column": str, "pattern": str}
        AND/OR:   {"type": "and"/"or", "left": condition, "right": condition}
        NOT:      {"type": "not", "condition": condition}
        EXISTS:   {"type": "exists", "rows": list}
        ANY/ALL:  {"type": "any_all", "column": str, "op": str, "qualifier": "ANY"/"ALL", "values": list}
    """

    COMPARISON_OPS = {"=", "!=", "<>", ">", "<", ">=", "<="}
    ARITHMETIC_OPS = {"+", "-", "*", "/", "%"}
    BITWISE_OPS    = {"&", "|", "^", "~", "<<", ">>"}

    @staticmethod
    def evaluate(condition: dict, row: list, column_index: dict) -> bool:
        """
        Evaluate a condition dict against a single row.
        Returns True if the row satisfies the condition, False otherwise.
        """
        ctype = condition["type"]

        if "subquery" in condition:
            names, rows = expressions.subquery_result(
                condition["subquery"], row, column_index)
            resolved = {k: v for k, v in condition.items() if k != "subquery"}
            if ctype == "exists":
                resolved["rows"] = rows
            else:
                if len(names) != 1:
                    raise ValueError("A subquery here must return one column.")
                resolved["values"] = [r[0] for r in rows]
                if ctype == "subquery_in":
                    resolved["type"] = ctype = "in"
            condition = resolved

        if ctype in ("and", "or"):
            results = (Expression.evaluate(condition["left"], row, column_index),
                       Expression.evaluate(condition["right"], row, column_index))
            decisive = ctype == "or"
            if decisive in results:
                return decisive
            return None if None in results else not decisive

        if ctype == "not":
            result = Expression.evaluate(condition["condition"], row, column_index)
            return None if result is None else not result

        if ctype == "exists":
            return len(condition["rows"]) > 0

        if ctype == "compare":
            return Expression._compare(
                expressions.value(condition["left"], row, column_index),
                condition["op"],
                expressions.value(condition["right"], row, column_index))

        if "expr" in condition:
            cell = expressions.value(condition["expr"], row, column_index)
        else:
            col = condition["column"]
            col_idx = Expression._find(col, column_index)
            if col_idx is None:
                raise ValueError(f"Column '{col}' does not exist.")
            cell = row[col_idx]

        if ctype == "is_null":
            return (cell is None) != bool(condition.get("negated"))

        if ctype == "any_all":
            results = [Expression._compare(cell, condition["op"], v)
                       for v in condition["values"]]
            decisive = condition["qualifier"] == "ANY"
            if decisive in results:
                return decisive
            return None if None in results else not decisive

        if ctype == "in":
            values = condition["values"]
            if not values:
                return False
            if cell is None:
                return None
            if cell in values:
                return True
            return None if None in values else False

        if cell is None:
            return None

        if ctype == "like":
            if not isinstance(cell, str):
                return False
            pattern = Expression._like_to_regex(condition["pattern"])
            return bool(re.fullmatch(pattern, cell, re.IGNORECASE))

        if ctype == "between":
            low, high = condition["low"], condition["high"]
            if low is None or high is None:
                return None
            return low <= cell <= high

        if ctype == "simple":
            op, value = condition["op"], condition["value"]
            if condition.get("value_is_name"):  # unquoted word: maybe a column
                other = Expression._find(value, column_index)
                if other is not None:
                    value = row[other]
            if "arithmetic" in condition:
                cell = Expression._apply_arithmetic(
                    cell, condition["arithmetic"]["op"],
                    condition["arithmetic"]["operand"])
            if op in Expression.COMPARISON_OPS:
                return Expression._compare(cell, op, value)
            if value is None:
                return None
            if op == "&":
                return bool(cell & value)
            if op == "|":
                return bool(cell | value)
            if op == "^":
                return bool(cell ^ value)
            if op == "<<":
                return bool(cell << value)
            if op == ">>":
                return bool(cell >> value)

        raise ValueError(f"Unknown condition type: {ctype}")

    @staticmethod
    def _find(name, column_index):
        """Position of a column, allowing unqualified names in join results."""
        if name in column_index:
            position = column_index[name]
            if position < 0:
                raise ValueError(f"Column '{name}' is ambiguous.")
            return position
        if getattr(column_index, "strict", False):
            return None
        bare = name.split(".")[-1]
        if bare in column_index:
            return column_index[bare]
        if "." in name:
            return None
        matches = [i for key, i in column_index.items()
                   if key.split(".")[-1] == name]
        if len(matches) > 1:
            raise ValueError(f"Column '{name}' is ambiguous.")
        return matches[0] if matches else None

    @staticmethod
    def _apply_arithmetic(value, op: str, operand):
        """
        Apply an arithmetic operator to a cell value before comparison.
        Used for expressions like WHERE salary + 5000 > 100000.
        """
        if op == "+":
            return value + operand
        if op == "-":
            return value - operand
        if op == "*":
            return value * operand
        if op == "/":
            if operand == 0:
                raise ValueError("Division by zero in WHERE clause.")
            return value / operand
        if op == "%":
            if operand == 0:
                raise ValueError("Modulo by zero in WHERE clause.")
            return value % operand
        raise ValueError(f"Unknown arithmetic operator: {op}")

    @staticmethod
    def _like_to_regex(pattern: str) -> str:
        """
        Convert a SQL LIKE pattern to a Python regex pattern.
        SQL wildcards:
            % matches any sequence of characters
            _ matches exactly one character
        All other regex special characters are escaped.
        """
        regex = ""
        for char in pattern:
            if char == "%":
                regex += ".*"
            elif char == "_":
                regex += "."
            else:
                regex += re.escape(char)
        return regex
    

    @staticmethod
    def _compare(left, op: str, right):
        if left is None or right is None:
            return None
        if op in ("=",):   return left == right
        if op in ("!=", "<>"): return left != right
        if op == ">":  return left > right
        if op == "<":  return left < right
        if op == ">=": return left >= right
        if op == "<=": return left <= right
        return False