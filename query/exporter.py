"""Export every table to JSON, Excel, or a zip of CSV or Parquet files."""
import csv
import io
import json
import os
import zipfile
from datetime import date, datetime, time
from decimal import Decimal
from types import SimpleNamespace


def _plain(value):
    """Text form for values that JSON and CSV have no type for."""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    return value


def _records(table):
    records = []
    for row in table.rows:
        record = {}
        for (name, kind), value in zip(table.columns, row):
            if kind == "json" and value is not None:
                record[name] = json.loads(value)
            else:
                record[name] = _plain(value)
        records.append(record)
    return records


def _json(tables, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({t.name: _records(t) for t in tables}, f,
                  indent=2, ensure_ascii=False)


def _xlsx(tables, path):
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)
    used = set()
    for table in tables:
        title, n = table.name[:31], 2  # Excel's sheet name limit
        while title.lower() in used:
            title, n = f"{table.name[:27]}_{n}", n + 1
        used.add(title.lower())
        sheet = book.create_sheet(title)
        sheet.append([name for name, _ in table.columns])
        for row in table.rows:
            cells = []
            for value in row:
                if isinstance(value, bytes):
                    value = value.hex()
                elif type(value) is int and abs(value) >= 10**15:
                    value = str(value)  # Excel would round it
                cells.append(value)
            sheet.append(cells)
            for cell, value in zip(sheet[sheet.max_row], cells):
                if isinstance(value, str):
                    cell.data_type = "s"  # "=..." stays text, not a formula
    book.save(path)


def _csv_zip(tables, path):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for table in tables:
            text = io.StringIO()
            writer = csv.writer(text)
            writer.writerow([name for name, _ in table.columns])
            writer.writerows([[_plain(v) for v in row] for row in table.rows])
            archive.writestr(f"{table.name}.csv", text.getvalue())


def _parquet_zip(tables, path):
    import pyarrow as pa
    import pyarrow.parquet as pq

    with zipfile.ZipFile(path, "w") as archive:
        for table in tables:
            columns = {name: pa.array([row[i] for row in table.rows])
                       for i, (name, _) in enumerate(table.columns)}
            buffer = io.BytesIO()
            pq.write_table(pa.table(columns), buffer)
            archive.writestr(f"{table.name}.parquet", buffer.getvalue())


WRITERS = {"JSON (*.json)": (_json, ".json"),
           "Excel (*.xlsx)": (_xlsx, ".xlsx"),
           "CSV zip (*.zip)": (_csv_zip, ".zip"),
           "Parquet zip (*.zip)": (_parquet_zip, ".zip")}


def export_database(db, path, kind):
    """Write all tables to path. Returns (table_count, final_path)."""
    if not db.tables:
        raise ValueError("There are no tables to export.")
    writer, suffix = WRITERS[kind]
    if not path.lower().endswith(suffix):
        path += suffix
    temp = path + ".tmp"
    try:
        writer(list(db.tables.values()), temp)
        os.replace(temp, path)  # a failed export never leaves half a file
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    return len(db.tables), path


RESULT_KINDS = ["CSV (*.csv)", "JSON (*.json)", "Excel (*.xlsx)",
                "Parquet (*.parquet)"]


def export_result(columns, rows, path, kind):
    """Write one query result to a single file. Returns the final path."""
    suffix = kind[kind.index("*") + 1:-1]
    if not path.lower().endswith(suffix):
        path += suffix

    names = []  # joins can repeat a column name, which would drop data
    for column in columns:
        name, n = str(column), 2
        while name in names:
            name, n = f"{column}_{n}", n + 1
        names.append(name)

    if suffix == ".csv":
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(names)
            writer.writerows([[_plain(v) for v in row] for row in rows])
    elif suffix == ".json":
        records = [{n: _plain(v) for n, v in zip(names, row)} for row in rows]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=2, ensure_ascii=False)
    elif suffix == ".xlsx":
        table = SimpleNamespace(
            name="results", columns=[(n, "") for n in names], rows=rows)
        _xlsx([table], path)
    else:
        import pyarrow as pa
        import pyarrow.parquet as pq
        pq.write_table(pa.table(
            {n: pa.array([row[i] for row in rows])
             for i, n in enumerate(names)}), path)
    return path