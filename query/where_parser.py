"""Tokenizer and recursive-descent parser for WHERE and HAVING clauses.

    or      := and (OR and)*
    and     := not (AND not)*
    not     := NOT not | primary
    primary := '(' or ')' | EXISTS subquery | column predicate
"""
import re

TOKEN = re.compile(r"""
    (?P<space>\s+)
  | (?P<string>[xX]'[^']*'|'(?:[^']|'')*'|"(?:[^"]|"")*")
  | (?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<word>[^\W\d][\w.]*)
  | (?P<op><>|!=|>=|<=|<<|>>|[=<>&|^+\-*/%(),])
""", re.VERBOSE)

COMPARISONS = ("=", "!=", "<>", "<", ">", "<=", ">=")
OPERATORS = COMPARISONS + ("&", "|", "^", "<<", ">>")


def tokenize(text: str) -> list:
    """Return (kind, text, start, end) tuples."""
    tokens, i = [], 0
    while i < len(text):
        match = TOKEN.match(text, i)
        if not match:
            raise ValueError(f"Unexpected character {text[i]!r} in: {text.strip()}")
        if match.lastgroup != "space":
            tokens.append((match.lastgroup, match.group(), i, match.end()))
        i = match.end()
    return tokens


class WhereParser:
    def __init__(self, text: str, parse_value):
        self.text, self.value_of = text, parse_value
        self.tokens, self.pos = tokenize(text), 0

    # ── token helpers ─────────────────────────────────────
    def _peek(self, offset=0) -> str:
        i = self.pos + offset
        return self.tokens[i][1].upper() if i < len(self.tokens) else ""

    def _take(self):
        if self.pos >= len(self.tokens):
            raise ValueError(f"Condition ends too early: {self.text.strip()}")
        self.pos += 1
        return self.tokens[self.pos - 1]

    def _accept(self, *words) -> bool:
        if self._peek() in words:
            self.pos += 1
            return True
        return False

    def _expect(self, word):
        if not self._accept(word):
            found = self._peek() or "the end"
            raise ValueError(f"Expected {word} but found {found}: {self.text.strip()}")

    # ── grammar ───────────────────────────────────────────
    def parse(self) -> dict:
        node = self._or()
        if self.pos < len(self.tokens):
            raise ValueError(
                f"Unexpected {self.tokens[self.pos][1]!r} in: {self.text.strip()}")
        return node

    def _or(self):
        node = self._and()
        while self._accept("OR"):
            node = {"type": "or", "left": node, "right": self._and()}
        return node

    def _and(self):
        node = self._not()
        while self._accept("AND"):
            node = {"type": "and", "left": node, "right": self._not()}
        return node

    def _not(self):
        if self._accept("NOT"):
            return {"type": "not", "condition": self._not()}
        if self._accept("("):
            node = self._or()
            self._expect(")")
            return node
        if self._accept("EXISTS"):
            return {"type": "exists", "subquery": self._subquery()}
        return self._predicate()

    def _subquery(self) -> str:
        """Consume a parenthesised query and return its source text."""
        self._expect("(")
        start, depth = self.pos, 1
        while depth:
            word = self._take()[1]
            depth += {"(": 1, ")": -1}.get(word, 0)
        first, last = self.tokens[start], self.tokens[self.pos - 2]
        return self.text[first[2]:last[3]]

    def _column(self) -> str:
        kind, word, start, _ = self._take()
        if kind != "word":
            raise ValueError(f"Expected a column name, found {word!r}.")
        if self._peek() == "(":  # aggregate in HAVING, e.g. COUNT(*)
            self._subquery()
            return self.text[start:self.tokens[self.pos - 1][3]].lower()
        return word.lower()

    def _literal(self):
        """Return (value, is_bare_word)."""
        sign = "-" if self._accept("-") else ""
        kind, word, _, _ = self._take()
        if kind == "op" or (sign and kind != "number"):
            raise ValueError(f"Expected a value, found {word!r}.")
        bare = kind == "word" and word.upper() not in ("NULL", "TRUE", "FALSE")
        return self.value_of(sign + word), bare

    def _predicate(self):
        column = self._column()

        arithmetic = None
        if self._peek() in ("+", "-", "*", "/", "%"):
            op = self._take()[1]
            arithmetic = {"op": op, "operand": self._literal()[0]}

        if self._accept("IS"):
            negated = self._accept("NOT")
            self._expect("NULL")
            return {"type": "is_null", "column": column, "negated": negated}

        if self._accept("NOT"):
            if self._peek() not in ("IN", "LIKE", "BETWEEN"):
                raise ValueError("NOT must be followed by IN, LIKE or BETWEEN.")
            return {"type": "not", "condition": self._membership(column)}

        if self._peek() in ("IN", "LIKE", "BETWEEN"):
            return self._membership(column)

        op = self._take()[1]
        if op not in OPERATORS:
            raise ValueError(f"Cannot parse condition: {self.text.strip()!r}")

        if self._peek() in ("ANY", "ALL"):
            qualifier = self._take()[1].upper()
            return {"type": "any_all", "column": column, "op": op,
                    "qualifier": qualifier, "subquery": self._subquery()}

        if self._peek() == "(" and self._peek(1) == "SELECT":
            raise ValueError("Comparing with a subquery is not supported yet. "
                             "Use IN, ANY or ALL.")

        value, bare = self._literal()
        condition = {"type": "simple", "column": column, "op": op, "value": value}
        if arithmetic:
            condition["arithmetic"] = arithmetic
        if bare:
            condition["value_is_name"] = True
        return condition

    def _membership(self, column):
        keyword = self._take()[1].upper()

        if keyword == "LIKE":
            word = self._take()[1]
            if word[0] in "'\"":
                word = word[1:-1]
            return {"type": "like", "column": column, "pattern": word}

        if keyword == "BETWEEN":
            low = self._literal()[0]
            self._expect("AND")
            return {"type": "between", "column": column,
                    "low": low, "high": self._literal()[0]}

        if self._peek(1) == "SELECT":
            return {"type": "subquery_in", "column": column,
                    "subquery": self._subquery()}
        self._expect("(")
        values = [self._literal()[0]]
        while self._accept(","):
            values.append(self._literal()[0])
        self._expect(")")
        return {"type": "in", "column": column, "values": values}