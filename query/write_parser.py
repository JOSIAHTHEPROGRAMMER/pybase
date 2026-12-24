"""Token-based parsing for INSERT, UPDATE and DELETE."""
from query import expressions
from query.where_parser import WhereParser

ARITHMETIC = ("+", "-", "*", "/", "%")


class WriteParser(WhereParser):
    """Reuses the WHERE parser's token helpers and literals."""

    def _name(self, what):
        kind, word, _, _ = self._take()
        if kind != "word":
            raise ValueError(f"Expected {what}, found {word!r}.")
        return word

    def _end(self):
        if self.pos < len(self.tokens):
            raise ValueError(f"Unexpected {self.tokens[self.pos][1]!r}.")

    def _where_text(self, statement):
        if not self._accept("WHERE"):
            raise ValueError(f"{statement} requires a WHERE clause.")
        if self.pos >= len(self.tokens):
            raise ValueError("WHERE needs a condition.")
        return self.text[self.tokens[self.pos][2]:]

    def insert(self):
        self._expect("INSERT")
        self._expect("INTO")
        table = self._name("a table name")
        self._expect("VALUES")
        self._expect("(")
        row = [self._literal()[0]]
        while self._accept(","):
            row.append(self._literal()[0])
        self._expect(")")
        self._end()  # one row per statement
        return table, row

    def delete(self):
        self._expect("DELETE")
        self._expect("FROM")
        table = self._name("a table name")
        return table, self._where_text("DELETE")

    def update(self):
        self._expect("UPDATE")
        table = self._name("a table name")
        self._expect("SET")
        assignments = [self._assignment()]
        while self._accept(","):
            assignments.append(self._assignment())
        return table, assignments, self._where_text("UPDATE")

    def _assignment(self):
        column = self._name("a column name").lower()
        self._expect("=")

        node = self.expression()
        if node[0] == "lit":
            return column, node[1]
        # salary = salary + 500 is worked out per row
        if (node[0] == "bin" and node[1] in ARITHMETIC
                and node[2] == ("col", column) and node[3][0] == "lit"):
            return column, {"type": "arithmetic", "op": node[1],
                            "operand": node[3][1]}
        if not expressions.has_column(node):  # 50000 + 1000 is known now
            result = expressions.value(node, [], {})
            if result is None:
                raise ValueError("SET expression has no value (division by zero?).")
            return column, result
        return column, {"type": "expr", "node": node}