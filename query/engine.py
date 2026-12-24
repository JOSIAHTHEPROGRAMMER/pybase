"""Runs SELECT queries, including subqueries, CTEs, views, joins and groups."""
import re

from query import expressions
from query.expression import Expression
from query.select_parser import (JOINS, _lowered, _split_commas, _text,
                                 _top_level, _words, find_set_operator)
from query.sql_parser import _parse_value, parse_conditions
from query.where_parser import WhereParser, tokenize

AGGREGATE = re.compile(r"(?is)^(count|sum|avg|min|max)\s*\((.*)\)$")
CLAUSES = [("FROM",), ("WHERE",), ("GROUP", "BY"), ("HAVING",),
           ("ORDER", "BY"), ("LIMIT",), ("OFFSET",)]


class Scope(dict):
    """Column name -> position. Notes when an outer query's column is read."""
    strict = True

    def __init__(self, engine, width):
        super().__init__()
        self.engine, self.width = engine, width

    def __getitem__(self, name):
        position = super().__getitem__(name)
        if position >= self.width:
            self.engine.used_outer = True
        return position


def _expression(text):
    parser = WhereParser(text, _parse_value)
    node = parser.expression()
    if parser.pos < len(parser.tokens):
        raise ValueError(f"Cannot read the expression: {text}")
    return node


def _walk(item):
    """Every ("col", name) or condition column inside a node or condition."""
    if isinstance(item, tuple) and item and item[0] == "col":
        yield item[1]
    elif isinstance(item, dict):
        if item.get("column"):
            yield item["column"]
        for part in item.values():
            yield from _walk(part)
    elif isinstance(item, (tuple, list)):
        for part in item:
            yield from _walk(part)


def _unique(rows):
    seen = []
    for row in rows:
        if row not in seen:
            seen.append(row)
    return seen


class Engine:
    def __init__(self, db):
        self.db, self.used_outer, self.cache = db, False, {}

    def query(self, sql, outer=None, ctes=None):
        """Return (column_names, rows)."""
        previous = expressions.run_subquery
        ctes = ctes or {}
        expressions.run_subquery = (
            lambda text, row, index: self._subquery(text, row, index, ctes))
        try:
            return self._query(sql.strip().rstrip(";"), outer, ctes)
        finally:
            expressions.run_subquery = previous

    def _subquery(self, sql, row, index, ctes):
        if sql in self.cache:
            return self.cache[sql]
        before, self.used_outer = self.used_outer, False
        result = self.query(sql, (row, index), ctes)
        if not self.used_outer and "case" not in sql.lower():
            self.cache[sql] = result
        self.used_outer = self.used_outer or before
        return result

    def _query(self, sql, outer, ctes):
        tokens = tokenize(sql)
        if tokens and tokens[0][1].upper() == "WITH":
            return self._with(sql, tokens, outer, ctes)
        combined = find_set_operator(sql)
        if combined:
            operator, left_sql, right_sql = combined
            names, left = self.query(left_sql, outer, ctes)
            other, right = self.query(right_sql, outer, ctes)
            if len(names) != len(other):
                raise ValueError(f"{operator} needs the same number of columns.")
            if operator == "UNION ALL":
                return names, left + right
            if operator == "UNION":
                return names, _unique(left + right)
            keep = operator == "INTERSECT"
            return names, _unique([r for r in left if (r in right) == keep])
        return self._select(sql, tokens, outer, ctes)

    def _with(self, sql, tokens, outer, ctes):
        ctes, i = dict(ctes), 1
        while True:
            if (i + 2 >= len(tokens) or tokens[i + 1][1].upper() != "AS"
                    or tokens[i + 2][1] != "("):
                raise ValueError("Use WITH name AS (SELECT ...). "
                                 "RECURSIVE is not supported yet.")
            name, start, depth = tokens[i][1].lower(), i + 3, 1
            i = start
            while depth:
                if i >= len(tokens):
                    raise ValueError("Missing ) after WITH.")
                depth += {"(": 1, ")": -1}.get(tokens[i][1], 0)
                i += 1
            ctes[name] = self.query(_text(sql, tokens[start:i - 1]), outer, ctes)
            if i < len(tokens) and tokens[i][1] == ",":
                i += 1
                continue
            return self.query(sql[tokens[i - 1][3]:], outer, ctes)

    def _clauses(self, sql, tokens):
        if not tokens or tokens[0][1].upper() != "SELECT":
            raise ValueError("Expected SELECT.")
        marks = []
        for i, _ in _top_level(tokens):
            for clause in CLAUSES:
                if _words(tokens, i, len(clause)) == clause:
                    marks.append((" ".join(clause), i, i + len(clause)))
        order = [" ".join(c) for c in CLAUSES]
        seen = [order.index(m[0]) for m in marks]
        if not marks or marks[0][0] != "FROM":
            raise ValueError("SELECT needs a FROM clause.")
        if seen != sorted(set(seen)):
            raise ValueError("Clauses are repeated or out of order.")
        body = {"SELECT": tokens[1:marks[0][1]]}
        ends = [m[1] for m in marks[1:]] + [len(tokens)]
        for (name, _, start), end in zip(marks, ends):
            body[name] = tokens[start:end]
        if not all(body.values()):
            raise ValueError("A clause is missing what follows it.")
        return body

    def _source(self, sql, tokens, outer, ctes):
        """Return (labels, rows, table_or_None) for one FROM item."""
        table = None
        if tokens and tokens[0][1] == "(":
            depth, end = 0, 0
            for end, token in enumerate(tokens):
                depth += {"(": 1, ")": -1}.get(token[1], 0)
                if not depth:
                    break
            names, rows = self.query(_text(sql, tokens[1:end]), outer, ctes)
            name, rest = None, tokens[end + 1:]
        else:
            if not tokens or tokens[0][0] != "word":
                raise ValueError("Expected a table name.")
            name, rest = tokens[0][1], tokens[1:]
            if name.lower() in ctes:
                names, rows = ctes[name.lower()]
            elif name in self.db.views:
                names, rows = self.query(self.db.views[name])
            else:
                table = self.db.get_table(name)
                names, rows = [c for c, _ in table.columns], table.rows
        words = [t[1] for t in rest]
        if words and words[0].upper() == "AS":
            words = words[1:]
        if len(words) > 1:
            raise ValueError(f"Unexpected {words[1]!r} in FROM.")
        alias = (words[0] if words else name or "subquery").lower()
        labels = [(alias, n.split(".")[-1], (name or alias).lower())
                  for n in names]
        return labels, rows, table

    def _scope(self, labels, outer):
        scope = Scope(self, len(labels))
        counts = {}
        for i, (alias, column, table) in enumerate(labels):
            scope[f"{alias}.{column}"] = i
            scope.setdefault(f"{table}.{column}", i)
            counts[column] = counts.get(column, 0) + 1
            scope[column] = i if counts[column] == 1 else -1  # -1: ambiguous
        if outer:
            for name, position in dict.items(outer[1]):
                scope.setdefault(name, len(labels) + position)
        return scope

    def _from(self, sql, tokens, where, outer, ctes):
        """Join the FROM items. Returns (labels, rows, scope, joined)."""
        cuts, i = [], 0
        while i < len(tokens):
            for length in (3, 2, 1):
                kind = JOINS.get(_words(tokens, i, length))
                if kind and i in dict(_top_level(tokens)):
                    cuts.append((i, length, kind))
                    i += length - 1
                    break
            i += 1
        first = tokens[:cuts[0][0]] if cuts else tokens
        labels, rows, table = self._source(sql, first, outer, ctes)

        # A single "column = value" filter can use the table's index
        if (table and not cuts and not outer and len(where) == 1
                and where[0]["type"] == "simple" and where[0]["op"] == "="
                and not where[0].get("value_is_name")
                and where[0]["value"] is not None
                and "arithmetic" not in where[0]
                and where[0]["column"] in [c for c, _ in table.columns]):
            rows = table.select_advanced(["*"], where)

        ends = [c[0] for c in cuts[1:]] + [len(tokens)]
        extra = outer[0] if outer else []
        for (start, length, kind), end in zip(cuts, ends):
            part = tokens[start + length:end]
            on = next((n for n, _ in _top_level(part)
                       if part[n][1].upper() == "ON"), None)
            if (on is None) != (kind == "CROSS"):
                raise ValueError("CROSS JOIN takes no ON; other joins require it.")
            right_labels, right_rows, _ = self._source(
                sql, part if on is None else part[:on], outer, ctes)
            conditions = ([] if on is None else
                          parse_conditions(_text(sql, part[on + 1:])))
            combined = labels + right_labels
            scope = self._scope(combined, outer)
            for condition in conditions:
                if (condition.get("value_is_name")
                        and Expression._find(condition["value"], scope) is None):
                    raise ValueError(f"Column '{condition['value']}' does not exist.")

            joined, matched = [], set()
            for left in rows:
                found = False
                for j, right in enumerate(right_rows):
                    row = list(left) + list(right)
                    if all(Expression.evaluate(c, row + extra, scope)
                           for c in conditions):
                        joined.append(row)
                        matched.add(j)
                        found = True
                if not found and kind in ("LEFT", "FULL"):
                    joined.append(list(left) + [None] * len(right_labels))
            if kind in ("RIGHT", "FULL"):
                joined += [[None] * len(labels) + list(r)
                           for j, r in enumerate(right_rows) if j not in matched]
            labels, rows = combined, joined
        return labels, rows, self._scope(labels, outer), bool(cuts)

    def _select(self, sql, tokens, outer, ctes):
        body = self._clauses(sql, tokens)
        where = (parse_conditions(_text(sql, body["WHERE"]))
                 if "WHERE" in body else [])
        if any(AGGREGATE.match(c) for c in _walk(where)):
            raise ValueError("Use HAVING, not WHERE, to filter on totals.")
        labels, rows, scope, joined = self._from(
            sql, body["FROM"], where, outer, ctes)
        extra = outer[0] if outer else []
        rows = [list(r) + extra for r in rows]
        rows = [r for r in rows
                if all(Expression.evaluate(c, r, scope) for c in where)]

        # SELECT list
        columns, distinct = body["SELECT"], False
        if columns and columns[0][1].upper() == "DISTINCT":
            columns, distinct = columns[1:], True
        if not columns:
            raise ValueError("SELECT needs at least one column.")
        nodes, headers, aliases = [], [], {}
        for item in _split_commas(columns):
            alias = None
            if len(item) > 2 and item[-2][1].upper() == "AS":
                alias, item = item[-1][1].lower(), item[:-2]
            text = _lowered(sql, item)
            if text == "*" or text.endswith(".*"):
                for i, (table, column, name) in enumerate(labels):
                    if text == "*" or text[:-2] in (table, name):
                        nodes.append(("col", f"{table}.{column}"))
                        headers.append(f"{table}.{column}" if joined else column)
                continue
            node = _expression(_text(sql, item))
            header = alias or text
            if not alias and node[0] == "col" and joined:
                position = Expression._find(node[1], scope)
                if position is not None and position < len(labels):
                    header = "{}.{}".format(*labels[position][:2])
            nodes.append(node)
            headers.append(header)
            if alias:
                aliases[alias] = node

        def named(part):
            text = _lowered(sql, part)
            return aliases.get(text) or _expression(_text(sql, part))

        group = [named(p) for p in _split_commas(body["GROUP BY"])] \
            if "GROUP BY" in body else []
        having = (parse_conditions(_text(sql, body["HAVING"]))
                  if "HAVING" in body else [])
        order = []
        for item in _split_commas(body["ORDER BY"]) if "ORDER BY" in body else []:
            direction = "ASC"
            if len(item) > 1 and item[-1][1].upper() in ("ASC", "DESC"):
                direction, item = item[-1][1].upper(), item[:-1]
            order.append((named(item), direction))

        totals = {c for c in _walk([nodes, having, [n for n, _ in order]])
                  if AGGREGATE.match(c)}
        if group or totals:
            rows, scope = self._group(rows, scope, group, totals, nodes)
        elif having:
            raise ValueError("HAVING needs GROUP BY or a total.")
        rows = [r for r in rows
                if all(Expression.evaluate(c, r, scope) for c in having)]

        for node, direction in reversed(order):
            def key(row, node=node):
                found = expressions.value(node, row, scope)
                return (found is None, found)
            rows = sorted(rows, key=key, reverse=direction == "DESC")

        result = [[expressions.value(n, r, scope) for n in nodes] for r in rows]
        if distinct:
            result = _unique(result)
        for name in ("OFFSET", "LIMIT"):
            if name in body and (len(body[name]) != 1
                                 or not body[name][0][1].isdigit()):
                raise ValueError(f"{name} needs one whole number.")
        if "OFFSET" in body:
            result = result[int(body["OFFSET"][0][1]):]
        if "LIMIT" in body:
            result = result[:int(body["LIMIT"][0][1])]
        return headers, result

    def _group(self, rows, scope, group, totals, nodes):
        keys = {Expression._find(n[1], scope) for n in group if n[0] == "col"}
        for node in nodes:
            if node in group:
                continue
            for name in _walk(node):
                if (not AGGREGATE.match(name)
                        and Expression._find(name, scope) not in keys):
                    raise ValueError(f"'{name}' must be in GROUP BY or a total.")

        groups = {}
        for row in rows:
            key = tuple(expressions.value(n, row, scope) for n in group)
            groups.setdefault(key, []).append(row)
        if not group and not groups:
            groups[()] = []  # totals over no rows still give one row

        width = len(next((m[0] for m in groups.values() if m), [])) \
            or max(dict.values(scope), default=-1) + 1
        grouped = Scope(self, scope.width)
        grouped.update(dict.items(scope))
        for offset, name in enumerate(sorted(totals)):
            grouped[name] = width + offset
        # totals are computed here, so they are not "outer" columns
        grouped.width = width + len(totals)

        result = []
        for members in groups.values():
            row = list(members[0]) if members else [None] * width
            for name in sorted(totals):
                row.append(self._total(name, members, scope))
            result.append(row)
        return result, grouped

    def _total(self, name, rows, scope):
        kind, inner = AGGREGATE.match(name).groups()
        kind, inner = kind.lower(), inner.strip()
        if kind == "count" and inner == "*":
            return len(rows)
        distinct = re.match(r"(?is)^distinct\s+(.*)$", inner)
        node = _expression(distinct[1] if distinct else inner)
        values = [expressions.value(node, r, scope) for r in rows]
        values = [v for v in values if v is not None]
        if distinct:
            values = _unique(values)
        if kind == "count":
            return len(values)
        if not values:
            return None
        if kind in ("sum", "avg"):
            total = sum(values[1:], values[0])
            return total if kind == "sum" else total / len(values)
        return min(values) if kind == "min" else max(values)