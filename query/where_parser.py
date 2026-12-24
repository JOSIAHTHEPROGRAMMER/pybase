"""Tokenizer and recursive-descent parser for WHERE and HAVING clauses.

    or      := and (OR and)*
    and     := not (AND not)*
    not     := NOT not | primary
    primary := '(' or ')' | EXISTS subquery | column predicate
"""
import re

from query.expressions import FUNCTIONS

AGGREGATES = ("COUNT", "SUM", "AVG", "MIN", "MAX")
WINDOW_ONLY = ("ROW_NUMBER", "RANK", "DENSE_RANK", "LAG", "LEAD")

TOKEN = re.compile(r"""
    (?P<space>\s+)
  | (?P<string>[xX]'[^']*'|'(?:[^']|'')*'|"(?:[^"]|"")*")
  | (?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<word>[^\W\d][\w.]*)
  | (?P<op>\|\||<>|!=|>=|<=|<<|>>|[=<>&|^+\-*/%(),])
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
        if self._peek() == "(":
            start = self.pos
            try:  # a bracketed condition, such as (a OR b)
                self.pos += 1
                node = self._or()
                self._expect(")")
                if self._peek() not in OPERATORS + ("+", "-", "*", "/", "%", "||"):
                    return node
            except ValueError:
                pass
            self.pos = start  # otherwise a bracketed value, such as (a + 1) * 2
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

    # ── value expressions ─────────────────────────────────
    def expression(self):
        node = self._term()
        while self._peek() in ("+", "-", "||"):
            op = self._take()[1]
            node = ("bin", op, node, self._term())
        return node

    def _term(self):
        node = self._factor()
        while self._peek() in ("*", "/", "%"):
            op = self._take()[1]
            node = ("bin", op, node, self._factor())
        return node

    def _factor(self):
        if self._accept("-"):
            inner = self._factor()
            if inner[0] == "lit" and isinstance(inner[1], (int, float)):
                return ("lit", -inner[1])
            return ("neg", inner)
        if self._peek() == "(" and self._peek(1) in ("SELECT", "WITH"):
            return ("subquery", self._subquery())
        if self._accept("("):
            node = self.expression()
            self._expect(")")
            return node
        if self._accept("CASE"):
            return self._case()

        kind, word, start, _ = self._take()
        if kind == "op":
            raise ValueError(f"Expected a value, found {word!r}.")
        if kind != "word" or word.upper() in ("NULL", "TRUE", "FALSE"):
            return ("lit", self.value_of(word))
        if self._peek() != "(":
            return ("col", word.lower())

        if word.upper() in AGGREGATES + WINDOW_ONLY:  # read as a result column
            self._subquery()
            if self._accept("OVER"):
                self._subquery()
            elif word.upper() in WINDOW_ONLY:
                raise ValueError(f"{word.upper()} needs OVER (...).")
            call = self.text[start:self.tokens[self.pos - 1][3]]
            return ("col", "".join(
                part if part[:1] in "'\"" else part.lower()
                for part in re.split(r"""('[^']*'|"[^"]*")""", call)))

        name = word.lower()
        if name not in FUNCTIONS and name not in ("coalesce", "nullif"):
            raise ValueError(f"Unknown function: {word}")
        self._expect("(")
        args = [self.expression()]
        while self._accept(","):
            args.append(self.expression())
        self._expect(")")
        return ("func", name, args)

    def _case(self):
        branches = []
        while self._accept("WHEN"):
            condition = self._or()
            self._expect("THEN")
            branches.append((condition, self.expression()))
        if not branches:
            raise ValueError("CASE needs at least one WHEN.")
        default = self.expression() if self._accept("ELSE") else ("lit", None)
        self._expect("END")
        return ("case", branches, default)

    def _literal(self):
        """Return (value, is_bare_word)."""
        sign = "-" if self._accept("-") else ""
        kind, word, _, _ = self._take()
        if kind == "op" or (sign and kind != "number"):
            raise ValueError(f"Expected a value, found {word!r}.")
        bare = kind == "word" and word.upper() not in ("NULL", "TRUE", "FALSE")
        return self.value_of(sign + word), bare

    def _predicate(self):
        left = self.expression()
        if self._peek() not in ("IS", "NOT", "IN", "LIKE", "BETWEEN"):
            return self._comparison(left)

        column = left[1] if left[0] == "col" else None
        node = self._test(column)
        if column is None:  # e.g. UPPER(name) LIKE 'A%'
            target = node["condition"] if node["type"] == "not" else node
            if "subquery" in target:
                raise ValueError("A subquery needs a plain column before IN.")
            target["expr"] = left
        return node

    def _test(self, column):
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

        raise ValueError(f"Cannot parse condition: {self.text.strip()!r}")

    def _comparison(self, left):
        op = self._take()[1]
        if op not in OPERATORS:
            raise ValueError(f"Cannot parse condition: {self.text.strip()!r}")

        column, arithmetic = None, None
        if left[0] == "col":
            column = left[1]
        elif (left[0] == "bin" and left[1] != "||" and left[2][0] == "col"
                and left[3][0] == "lit"):
            column = left[2][1]
            arithmetic = {"op": left[1], "operand": left[3][1]}

        if self._peek() in ("ANY", "ALL"):
            if column is None or arithmetic:
                raise ValueError("ANY and ALL need a plain column.")
            qualifier = self._take()[1].upper()
            return {"type": "any_all", "column": column, "op": op,
                    "qualifier": qualifier, "subquery": self._subquery()}

        start = self.pos
        right = self.expression()
        bare = right[0] == "col" and self.pos == start + 1
        if column is not None and (right[0] == "lit" or bare):
            condition = {"type": "simple", "column": column, "op": op,
                         "value": self.value_of(self.tokens[start][1]) if bare
                         else right[1]}
            if arithmetic:
                condition["arithmetic"] = arithmetic
            if bare:
                condition["value_is_name"] = True
            return condition

        if op not in COMPARISONS:
            raise ValueError(f"{op} needs a column and a plain value.")
        return {"type": "compare", "op": op, "left": left, "right": right}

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