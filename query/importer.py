"""Import JSON, CSV, Excel (.xlsx) and Parquet files into a new table."""
import csv
import json
import re
from contextlib import ExitStack, contextmanager
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path


def _clean(name, fallback):
    name = re.sub(r"\W+", "_", str(name or "").strip().lower()).strip("_") or fallback
    return f"t_{name}" if name[0].isdigit() else name


def _read_json(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise ValueError("JSON must be an object or a list of objects.")
    headers = list(dict.fromkeys(k for r in data for k in r))
    return headers, [[r.get(h) for h in headers] for r in data]


def _parse_text(value):
    """CSV gives only strings. Leading zeros (IDs, phone numbers) stay text."""
    s = value.strip()
    if not s:
        return None
    if s.lower() in ("true", "false"):
        return s.lower() == "true"
    if re.fullmatch(r"-?(0|[1-9]\d*)", s):
        return int(s)
    if re.fullmatch(r"-?(0|[1-9]\d*)\.\d+", s):
        return float(s)
    return value


def _read_csv(path):
    with path.open(newline="", encoding="utf-8-sig") as f:
        lines = list(csv.reader(f))
    if not lines:
        raise ValueError("File is empty.")
    return lines[0], [[v if v.strip() else None for v in line] for line in lines[1:] if line]


def _read_xlsx(path):
    """Return one (sheet_name, headers, rows) per non-empty sheet."""
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError("Excel import needs: pip install openpyxl")
    book = load_workbook(path, read_only=True, data_only=True)
    found = []
    try:
        for sheet in book.worksheets:
            lines = [list(r) for r in sheet.iter_rows(values_only=True)
                     if any(v is not None for v in r)]
            if lines:
                found.append((sheet.title, lines[0], lines[1:]))
    finally:
        book.close()
    if not found:
        raise ValueError("The workbook is empty.")
    return found


def _read_parquet(path):
    try:
        import pyarrow.parquet as pq
    except ImportError:
        raise ValueError("Parquet import needs: pip install pyarrow")
    data = pq.read_table(path)
    columns = [c.to_pylist() for c in data.columns]
    return data.column_names, [list(r) for r in zip(*columns)]


READERS = {".json": _read_json, ".csv": _read_csv,
           ".xlsx": _read_xlsx, ".parquet": _read_parquet}


def _infer(values):
    """Pick a column type and a converter that fit every non-null value."""
    present = [v for v in values if v is not None]
    kinds = {type(v) for v in present}
    if not present:
        return "text", str
    if kinds == {bool}:
        return "boolean", bool
    if kinds == {int}:
        low, high = min(present), max(present)
        if -2**31 <= low and high < 2**31:
            return "int", int
        if -2**63 <= low and high < 2**63:
            return "bigint", int
        return "text", str
    if kinds <= {int, float, Decimal}:
        return "float", float
    if kinds == {datetime}:
        if all(v.time() == time() for v in present):
            return "date", lambda v: v.date()
        return "datetime", lambda v: (
            v.astimezone(timezone.utc).replace(tzinfo=None) if v.tzinfo else v)
    if kinds == {date}:
        return "date", lambda v: v
    if kinds == {time}:
        return "time", lambda v: v
    if kinds == {bytes}:
        return "blob", lambda v: v
    if kinds <= {dict, list}:
        return "json", json.dumps
    return "text", str


TYPES = ["int", "bigint", "float", "boolean", "text", "date", "datetime",
         "time", "json", "blob"]


def _sources(path):
    """List of (name, headers, rows) found in the file."""
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        found = _read_xlsx(path)
        return found if len(found) > 1 else [(path.stem, *found[0][1:])]
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        # {"users": [{...}], "orders": [{...}]} means several tables
        if isinstance(data, dict) and data and all(
                isinstance(v, list) and all(isinstance(r, dict) for r in v)
                for v in data.values()) and any(data.values()):
            found = []
            for name, records in data.items():
                if not records:
                    continue  # no rows means no column names to create
                heads = list(dict.fromkeys(k for r in records for k in r))
                found.append((name, heads,
                              [[r.get(h) for h in heads] for r in records]))
            return found
    reader = READERS.get(suffix)
    if reader is None:
        raise ValueError(f"Unsupported file type: {path.suffix}")
    return [(path.stem, *reader(path))]


def load_file(file_path):
    """Read a file into a list of table dicts with suggested column types."""
    path = Path(file_path)
    from_text = path.suffix.lower() == ".csv"
    tables = []
    for source, headers, rows in _sources(path):
        names = []
        for i, header in enumerate(headers):
            base = name = _clean(header, f"col{i + 1}")
            n = 2
            while name in names:
                name, n = f"{base}_{n}", n + 1
            names.append(name)
        width = len(names)
        rows = [(list(r) + [None] * width)[:width] for r in rows]
        types = []
        for i in range(width):
            values = [r[i] for r in rows]
            if from_text:
                values = [None if v is None else _parse_text(v) for v in values]
            types.append(_infer(values)[0])
        tables.append({"name": _clean(source, "imported"), "columns": names,
                       "types": types, "rows": rows})
    return tables


def convert(value, column_type):
    """Turn a file value into the Python value a column expects."""
    if value is None:
        return None
    base = column_type.split("(")[0]
    text = str(value).strip()
    if base in ("int", "bigint", "smallint", "tinyint"):
        if isinstance(value, (float, Decimal)) and value != int(value):
            raise ValueError(f"{value} is not a whole number")
        number = int(value)
        bits = {"int": 32, "bigint": 64}.get(base)
        if bits and not -2**(bits - 1) <= number < 2**(bits - 1):
            raise ValueError(f"{number} is out of range for {base}")
        return number
    if base == "float":
        return float(value)
    if base == "boolean":
        lookup = {"true": True, "1": True, "false": False, "0": False}
        if text.lower() not in lookup:
            raise ValueError(f"{value!r} is not true or false")
        return lookup[text.lower()]
    if base == "date":
        if isinstance(value, datetime):
            return value.date()
        return value if isinstance(value, date) else date.fromisoformat(text)
    if base in ("datetime", "timestamp"):
        if not isinstance(value, datetime):
            value = datetime.fromisoformat(text)
        if value.tzinfo:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    if base == "time":
        return value if isinstance(value, time) else time.fromisoformat(text)
    if base == "blob":
        return value if isinstance(value, bytes) else str(value).encode()
    if base in ("decimal", "money"):
        return Decimal(text)
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


@contextmanager
def _undo_on_error(table):
    """Put a table's in-memory state back if an import fails."""
    count = len(table.rows)
    counter = dict(table.auto_increment) if table.auto_increment else None
    try:
        yield
    except BaseException:
        del table.rows[count:]
        del table.row_offsets[count:]
        columns = [c for c, _ in table.columns]
        manager = table.index_manager
        for key in list(manager.indexes):
            if isinstance(key, tuple):
                manager.rebuild_composite(
                    key, table.rows, [columns.index(c) for c in key])
            else:
                manager.rebuild(key, table.rows, columns.index(key))
        for key in list(manager.hash_indexes):
            manager.rebuild_hash(key, table.rows, columns.index(key))
        if counter:
            table.auto_increment.update(counter)
            table._persist_schema()
        raise


def key_problem(plan, column):
    """Why this column cannot be the primary key, or None if it can."""
    index = plan["columns"].index(column)
    column_type = plan["types"][index]
    seen = set()
    for number, row in enumerate(plan["rows"], start=1):
        try:
            value = convert(row[index], column_type)
        except (ValueError, TypeError, ArithmeticError) as exc:
            return f"'{column}' row {number}: {exc}"
        if value is None:
            return f"'{column}' is empty in row {number}."
        if value in seen:
            return f"'{column}' repeats the value {value!r} in row {number}."
        seen.add(value)
    return None


def import_tables(db, plans, progress=None):
    """
    Import several tables. Each plan is a load_file() dict, where "name" is
    the target. An existing name means append, and any bad row cancels the
    whole import. New tables skip bad rows and report them.
    Returns (list of (name, inserted), errors).
    """
    if db.in_transaction():
        raise ValueError("COMMIT or ROLLBACK before importing.")
    names = [p["name"] for p in plans]
    if len(set(names)) != len(names):
        raise ValueError("Two tables have the same target name.")
    for plan in plans:
        if plan["name"] in db.tables:
            known = {c for c, _ in db.tables[plan["name"]].columns}
            extra = [c for c in plan["columns"] if c not in known]
            if extra:
                raise ValueError(
                    f"'{plan['name']}' has no column(s): {', '.join(extra)}")

    for plan in plans:
        key = plan.get("primary_key")
        if key and plan["name"] not in db.tables:
            problem = key_problem(plan, key)
            if problem:
                raise ValueError(f"{plan['name']}: {problem}")

    total = sum(len(p["rows"]) for p in plans)
    done, results, errors, created = 0, [], [], []
    try:
        with ExitStack() as stack:
            for plan in plans:
                name = plan["name"]
                append = name in db.tables
                if append:
                    table = db.tables[name]
                else:
                    table = db.create_table(
                        name, list(zip(plan["columns"], plan["types"])))
                    created.append(name)
                    if plan.get("primary_key"):
                        table.set_primary_key(plan["primary_key"])
                stack.enter_context(table.pager.batch())
                stack.enter_context(_undo_on_error(table))
                inserted = 0
                for number, row in enumerate(plan["rows"], start=1):
                    values = dict(zip(plan["columns"], row))
                    try:
                        table.insert([convert(values.get(c), t)
                                      for c, t in table.columns], db=db)
                        inserted += 1
                    except (ValueError, TypeError, ArithmeticError) as exc:
                        message = f"{name} row {number}: {exc}"
                        if append:
                            raise ValueError(f"Nothing was imported. {message}")
                        errors.append(message)
                    done += 1
                    if progress and (done % 100 == 0 or done == total):
                        progress(done, total)
                results.append((name, inserted))
    except Exception:
        for name in created:
            db.drop_table(name)
        raise
    return results, errors


def import_file(db, file_path, table_name=None, progress=None):
    """Import the first table in a file. Returns (name, inserted, errors)."""
    plan = load_file(file_path)[0]
    if table_name:
        plan["name"] = _clean(table_name, "imported")
    results, errors = import_tables(db, [plan], progress)
    return (*results[0], errors)