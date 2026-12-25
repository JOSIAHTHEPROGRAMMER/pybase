"""Runs SELECT queries, including subqueries, CTEs, views, joins and groups."""
import re

from query import expressions
from query.expression import Expression
from query.select_parser import (JOINS, _lowered, _split_commas, _text,
                                 _top_level, _words, find_set_operator)
from query.sql_parser import _parse_value, parse_conditions
from query.where_parser import WhereParser, tokenize

AGGREGATE = re.compile(r"(?is)^(count|sum|avg|min|max)\s*\((.*)\)$")
WINDOW = re.compile(r"(?is)^(\w+)\s*\(.*\)\s*over\s*\(.*\)$")
MAX_RECURSION = 1000
CLAUSES = [("FROM",), ("WHERE",), ("GROUP", "BY"), ("HAVING",),
           ("ORDER", "BY"), ("LIMIT",), ("OFFSET",)]


class Scope(dict):
    """Column name -> position. Notes which outer query columns get read."""
    strict = True

    def __init__(self, engine, outer=()):
        super().__init__()
        self.engine, self.outer = engine, set(outer)

    def __getitem__(self, name):
        if name in self.outer:
            self.engine.reads.add(name)
        return super().__getitem__(name)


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


def _window_parts(name):
    """Split 'fn(args) over (partition by .. order by ..)' into its pieces."""
    tokens = tokenize(name)
    depth, close = 0, 0
    for close in range(1, len(tokens)):
        depth += {"(": 1, ")": -1}.get(tokens[close][1], 0)
        if not depth:
            break
    args = tokens[2:close]
    spec = tokens[close + 3:-1]
    marks = [(i, word) for i, word in _top_level(spec)
             if word in ("PARTITION", "ORDER")
             and _words(spec, i + 1, 1) == ("BY",)]
    if spec and (not marks or marks[0][0] != 0):
        raise ValueError("OVER supports PARTITION BY and ORDER BY only.")
    partition, order = [], []
    ends = [i for i, _ in marks[1:]] + [len(spec)]
    for (start, word), end in zip(marks, ends):
        for item in _split_commas(spec[start + 2:end]):
            direction = "ASC"
            if len(item) > 1 and item[-1][1].upper() in ("ASC", "DESC"):
                direction, item = item[-1][1].upper(), item[:-1]
            node = _expression(_text(name, item))
            if word == "PARTITION":
                partition.append(node)
            else:
                order.append((node, direction))
    return (tokens[0][1].lower(), _text(name, args), partition, order)


def _inside(name):
    """Expression nodes used by a window call."""
    _, args, partition, order = _window_parts(name)
    nodes = []
    if args and args != "*":
        tokens = tokenize(args)
        nodes = [_expression(_text(args, p)) for p in _split_commas(tokens)]
    return nodes + partition + [n for n, _ in order]


def _sort(rows, order, scope):
    for node, direction in reversed(order):
        def key(row, node=node):
            found = expressions.value(node, row, scope)
            return (found is None, found)
        rows = sorted(rows, key=key, reverse=direction == "DESC")
    return rows


def _unique(rows):
    seen = []
    for row in rows:
        if row not in seen:
            seen.append(row)
    return seen


class Engine:
    def __init__(self, db):
        self.db, self.cache, self.reads = db, {}, set()
        self.notes = {}  # plan step -> times used, for EXPLAIN ANALYZE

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

    def note(self, step):
        self.notes[step] = self.notes.get(step, 0) + 1

    def _subquery(self, sql, row, index, ctes):
        """
        Run a subquery, reusing an earlier result when the outer values it
        read are the same. An uncorrelated subquery therefore runs once.
        """
        for names, results in self.cache.get(sql, {}).items():
            values = tuple(row[index[n]] for n in names)  # also marks them read
            if values in results:
                self.note("subquery result reused")
                return results[values]
        before, self.reads = self.reads, set()
        self.note("subquery run")
        result = self.query(sql, (row, index), ctes)
        names, self.reads = tuple(sorted(self.reads)), before
        values = tuple(row[index[n]] for n in names)
        self.cache.setdefault(sql, {}).setdefault(names, {})[values] = result
        return result

    def _lookup(self, table, where):
        """Rows from an index for one of the ANDed conditions, or None."""
        columns = {c for c, _ in table.columns}
        manager = table.index_manager
        equal = {c["column"]: c["value"] for c in where
                 if c["type"] == "simple" and c["op"] == "="
                 and c["value"] is not None
                 and not c.get("value_is_name") and "arithmetic" not in c}
        for key in manager.indexes:  # composite indexes have tuple keys
            if isinstance(key, tuple) and all(k in equal for k in key):
                self.note(f"composite index lookup on {table.name}{key}")
                return manager.indexes[key].search(tuple(equal[k] for k in key))
        for c in where:
            column = c.get("column")
            if column not in columns or "arithmetic" in c or c.get("value_is_name"):
                continue
            low = high = None
            if c["type"] == "between":
                low, high = c["low"], c["high"]
            elif c["type"] == "simple" and c["value"] is not None:
                if c["op"] == "=":
                    if manager.has_hash_index(column):
                        self.note(f"hash index lookup on {table.name}.{column}")
                        return manager.search_hash(column, c["value"]) or []
                    low = high = c["value"]
                elif c["op"] in (">", ">="):
                    low = c["value"]
                elif c["op"] in ("<", "<="):
                    high = c["value"]
            if (low is None and high is None) or not manager.has_index(column):
                continue
            try:
                rows = manager.indexes[column].range(low, high)
            except TypeError:  # value type differs from the column's
                continue
            self.note(f"B-tree index scan on {table.name}.{column}")
            return rows
        return None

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
        recursive = len(tokens) > 1 and tokens[1][1].upper() == "RECURSIVE"
        i += recursive

        def closing(start):
            depth = 0
            for j in range(start, len(tokens)):
                depth += {"(": 1, ")": -1}.get(tokens[j][1], 0)
                if not depth:
                    return j
            raise ValueError("Missing ) after WITH.")

        while True:
            if i + 2 >= len(tokens):
                raise ValueError("Use WITH name AS (SELECT ...).")
            name, i, columns = tokens[i][1].lower(), i + 1, None
            if tokens[i][1] == "(":
                end = closing(i)
                columns = [t[1].lower() for t in tokens[i + 1:end] if t[1] != ","]
                i = end + 1
            if (i + 1 >= len(tokens) or tokens[i][1].upper() != "AS"
                    or tokens[i + 1][1] != "("):
                raise ValueError("Use WITH name AS (SELECT ...).")
            end = closing(i + 1)
            body = _text(sql, tokens[i + 2:end])
            i = end + 1
            ctes[name] = self._cte(name, columns, body, recursive, outer, ctes)
            self.cache.clear()  # names may now mean something else
            if i < len(tokens) and tokens[i][1] == ",":
                i += 1
                continue
            return self.query(sql[tokens[i - 1][3]:], outer, ctes)

    def _cte(self, name, columns, body, recursive, outer, ctes):
        def renamed(names):
            if columns and len(columns) != len(names):
                raise ValueError(f"'{name}' lists the wrong number of columns.")
            return columns or names

        refers = any(t[1].lower() == name for t in tokenize(body))
        split = find_set_operator(body) if recursive and refers else None
        if not split:
            names, rows = self.query(body, outer, ctes)
            return renamed(names), rows

        operator, anchor, step = split
        if not operator.startswith("UNION"):
            raise ValueError("A recursive query needs UNION or UNION ALL.")
        names, working = self.query(anchor, outer, ctes)
        names = renamed(names)
        total = list(working) if operator == "UNION ALL" else _unique(working)
        for _ in range(MAX_RECURSION):
            if not working:
                return names, total
            self.cache.clear()
            _, found = self.query(step, outer, {**ctes, name: (names, working)})
            if operator == "UNION":
                found = [r for r in _unique(found) if r not in total]
            total += found
            working = found
        raise ValueError(f"Recursion stopped after {MAX_RECURSION} steps.")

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
        if marks and marks[0][0] != "FROM":
            raise ValueError("SELECT needs FROM before other clauses.")
        if seen != sorted(set(seen)):
            raise ValueError("Clauses are repeated or out of order.")
        body = {"SELECT": tokens[1:marks[0][1] if marks else len(tokens)]}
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
        scope = Scope(self, ())
        counts = {}
        for i, (alias, column, table) in enumerate(labels):
            scope[f"{alias}.{column}"] = i
            scope.setdefault(f"{table}.{column}", i)
            counts[column] = counts.get(column, 0) + 1
            scope[column] = i if counts[column] == 1 else -1  # -1: ambiguous
        if outer:
            for name, position in dict.items(outer[1]):
                if name not in scope:
                    scope[name] = len(labels) + position
                    scope.outer.add(name)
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

        if table:
            found = None if cuts else self._lookup(table, where)
            if found is None:
                self.note(f"full scan of {table.name} ({len(rows)} rows)")
            else:
                rows = found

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

            # column = column lets us hash one side instead of comparing all pairs
            buckets = None
            if len(conditions) == 1 and conditions[0].get("value_is_name") \
                    and conditions[0]["op"] == "=" \
                    and "arithmetic" not in conditions[0]:
                a = Expression._find(conditions[0]["column"], scope)
                b = Expression._find(conditions[0]["value"], scope)
                if a is not None and b is not None:
                    a, b = sorted((a, b))
                    if a < len(labels) <= b < len(combined):
                        buckets = {}
                        for j, right in enumerate(right_rows):
                            key = right[b - len(labels)]
                            if key is not None:
                                buckets.setdefault(key, []).append(j)
            self.note("hash join" if buckets is not None else "nested loop join")

            joined, matched = [], set()
            for left in rows:
                found = False
                candidates = (range(len(right_rows)) if buckets is None
                              else buckets.get(left[a], []))
                for j in candidates:
                    right = right_rows[j]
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
        if "FROM" in body:
            labels, rows, scope, joined = self._from(
                sql, body["FROM"], where, outer, ctes)
        else:  # SELECT 1 + 1
            labels, rows, joined = [], [[]], False
            scope = self._scope(labels, outer)
        extra = outer[0] if outer else []
        rows = [list(r) + extra for r in rows]
        rows = [r for r in rows
                if all(Expression.evaluate(c, r, scope)
                       for c in sorted(where, key=lambda c: "subquery" in str(c)))]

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
            node = named(item)
            if node[0] == "lit":
                raise ValueError("ORDER BY needs a column or expression, "
                                 "not a position or constant.")
            order.append((node, direction))

        if any(WINDOW.match(c) for c in _walk([where, having, group])):
            raise ValueError("Window functions only go in SELECT or ORDER BY.")
        used = list(_walk([nodes, having, [n for n, _ in order]]))
        for name in [c for c in used if WINDOW.match(c)]:
            used += _walk(_inside(name))
        totals = {c for c in used
                  if AGGREGATE.match(c) and not WINDOW.match(c)}
        if group or totals:
            rows, scope = self._group(rows, scope, group, totals, nodes)
        elif having:
            raise ValueError("HAVING needs GROUP BY or a total.")
        rows = [r for r in rows
                if all(Expression.evaluate(c, r, scope) for c in having)]

        windows = {c for c in _walk([nodes, [n for n, _ in order]])
                   if WINDOW.match(c)}
        if windows:
            rows, scope = self._windows(rows, scope, windows)
        rows = _sort(rows, order, scope)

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
            names = []
            for name in _walk(node):
                names += _walk(_inside(name)) if WINDOW.match(name) else [name]
            for name in names:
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
        grouped = Scope(self, scope.outer)
        grouped.update(dict.items(scope))
        for offset, name in enumerate(sorted(totals)):
            grouped[name] = width + offset

        result = []
        for members in groups.values():
            row = list(members[0]) if members else [None] * width
            for name in sorted(totals):
                row.append(self._total(name, members, scope))
            result.append(row)
        return result, grouped

    def _windows(self, rows, scope, windows):
        start = len(rows[0]) if rows else max(dict.values(scope), default=-1) + 1
        extended = Scope(self, scope.outer)
        extended.update(dict.items(scope))
        output = [list(r) for r in rows]
        for offset, name in enumerate(sorted(windows)):
            extended[name] = start + offset
            function, args, partition, order = _window_parts(name)
            results = [None] * len(rows)
            groups = {}
            for i, row in enumerate(rows):
                key = tuple(expressions.value(n, row, scope) for n in partition)
                groups.setdefault(key, []).append(i)
            for members in groups.values():
                numbered = [list(rows[i]) + [i] for i in members]
                ordered = _sort(numbered, order, scope)
                keys = [[expressions.value(n, r, scope) for n, _ in order]
                        for r in ordered]
                self._fill(function, args, ordered, keys, scope, results)
            for i, row in enumerate(output):
                row.append(results[i])
        return output, extended

    def _fill(self, function, args, ordered, keys, scope, results):
        """Compute one window function over one sorted partition."""
        parts = ([_expression(_text(args, p))
                  for p in _split_commas(tokenize(args))]
                 if args and args != "*" else [])
        rank = dense = 0
        for n, row in enumerate(ordered):
            if n == 0 or keys[n] != keys[n - 1]:
                rank, dense = n + 1, dense + 1
            if function == "row_number":
                result = n + 1
            elif function == "rank":
                result = rank
            elif function == "dense_rank":
                result = dense
            elif function in ("lag", "lead"):
                if not parts:
                    raise ValueError(f"{function.upper()} needs a column.")
                step = (expressions.value(parts[1], row, scope)
                        if len(parts) > 1 else 1)
                other = n - step if function == "lag" else n + step
                if 0 <= other < len(ordered):
                    result = expressions.value(parts[0], ordered[other], scope)
                else:
                    result = (expressions.value(parts[2], row, scope)
                              if len(parts) > 2 else None)
            else:  # running total; rows that tie share a value
                end = n
                while end + 1 < len(ordered) and keys[end + 1] == keys[n]:
                    end += 1
                result = self._total(f"{function}({args})",
                                     ordered[:end + 1], scope)
            results[row[-1]] = result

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