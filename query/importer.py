"""Import JSON, CSV, Excel (.xlsx) and Parquet files into a new table."""
import csv
import json
import re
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
    return lines[0], [[_parse_text(v) for v in line] for line in lines[1:] if line]


def _read_xlsx(path):
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError("Excel import needs: pip install openpyxl")
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        lines = [list(r) for r in book.worksheets[0].iter_rows(values_only=True)
                 if any(v is not None for v in r)]
    finally:
        book.close()
    if not lines:
        raise ValueError("The first sheet is empty.")
    return lines[0], lines[1:]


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


def import_file(db, file_path, table_name=None, progress=None):
    """Create a table from a file. Returns (table_name, inserted, errors)."""
    path = Path(file_path)
    reader = READERS.get(path.suffix.lower())
    if reader is None:
        raise ValueError(f"Unsupported file type: {path.suffix}")
    if db.in_transaction():
        raise ValueError("COMMIT or ROLLBACK before importing.")

    headers, rows = reader(path)
    if not headers:
        raise ValueError("No columns found.")

    names = []
    for i, header in enumerate(headers):
        base = name = _clean(header, f"col{i + 1}")
        n = 2
        while name in names:
            name, n = f"{base}_{n}", n + 1
        names.append(name)

    width = len(names)
    rows = [(list(r) + [None] * width)[:width] for r in rows]
    types = [_infer([r[i] for r in rows]) for i in range(width)]

    table_name = _clean(table_name or path.stem, "imported")
    table = db.create_table(table_name, [(n, t[0]) for n, t in zip(names, types)])

    inserted, errors = 0, []
    try:
        with table.pager.batch():
            for number, row in enumerate(rows, start=1):
                try:
                    table.insert([None if v is None else convert(v)
                                  for v, (_, convert) in zip(row, types)], db=db)
                    inserted += 1
                except (ValueError, TypeError) as exc:
                    errors.append(f"Row {number}: {exc}")
                if progress and (number % 100 == 0 or number == len(rows)):
                    progress(number, len(rows))
    except Exception:
        db.drop_table(table_name)  # all or nothing on unexpected failures
        raise
    return table_name, inserted, errors