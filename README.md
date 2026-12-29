# PyBase

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat&logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green?style=flat)
![Coverage](https://img.shields.io/badge/Coverage-60%25%20Required-brightgreen)
[![Build and Test](https://github.com/JOSIAHTHEPROGRAMMER/pybase/actions/workflows/tests.yml/badge.svg)](https://github.com/JOSIAHTHEPROGRAMMER/pybase/actions/workflows/tests.yml)
![GUI](https://img.shields.io/badge/GUI-PyQt6-41CD52?style=flat&logo=qt&logoColor=white)
![Storage](https://img.shields.io/badge/Storage-Binary%20%2B%20JSON-orange?style=flat)

PyBase is a minimal relational database engine built from scratch in Python, with the engine written in plain Python. The only external libraries are PyQt6 and matplotlib for the GUI, and openpyxl and pyarrow for Excel and Parquet import and export. It implements real database internals: custom variable length binary storage with tombstone deletes, B-Tree and hash indexing, schema persistence, a full constraint system, transactions with savepoints, a complete query system with joins and subqueries, DDL operations, views, user defined composite types, and stored procedures. The GUI also imports and exports JSON, CSV, Excel and Parquet data, and backs up and restores the whole database.

## Preview

<img width="1918" height="1012" alt="PyBase GUI" src="https://github.com/user-attachments/assets/7e0a8dfa-d84a-4d62-a828-9ac1ff241972" />

## Features

**Core Engine**

Full CRUD with `CREATE TABLE`, `INSERT`, `SELECT`, `UPDATE`, `DELETE`, `DROP TABLE`, and `DROP DATABASE`. SQL-like syntax with case-insensitive keywords and all column names normalised to lowercase. Rows are stored in binary `.db` files using a variable length tombstone format, and schemas in `.schema` JSON files. B-Tree indexing via `CREATE INDEX` gives O(log n) equality lookups, auto-maintained on insert, update, and delete. Hash indexing via `CREATE HASH INDEX` gives O(1) equality lookups. Composite indexes are supported across multiple columns. Queries run through a tokenizer-based parser and a query engine that supports subqueries, CTEs and window functions. Multi-statement scripts separated by semicolons are supported, including scripts containing a `CREATE PROCEDURE` body whose own internal semicolons are correctly preserved rather than treated as statement separators. All SQL parsing and dispatch logic is shared between the CLI and the GUI through one execution layer, so both surfaces behave identically.

**Storage Engine**

Rows are stored with a one byte tombstone flag and a four byte length prefix, allowing variable length data like `TEXT` and `BLOB` to live alongside fixed width types in the same file. Deletes write a tombstone byte in place rather than rewriting the whole file, making deletes a constant time operation regardless of table size. `COMPACT TABLE` reclaims space from tombstoned rows by rewriting the file with only live rows. In memory row offsets are tracked so deletes always target the exact byte position of a row without a full file scan.

**Constraints**

`PRIMARY KEY` enforces UNIQUE + NOT NULL on single or composite columns. `UNIQUE`, `NOT NULL`, `DEFAULT`, and `CHECK` are all enforced on insert and update. `AUTO_INCREMENT` persists its counter to the schema so values are never reused after a restart, and the counter is never advanced on a failed insert. Foreign keys use `REFERENCES` syntax and are enforced on insert, update, and commit. `ON DELETE CASCADE` and `ON UPDATE CASCADE` are both supported. Without them, deleting or changing a value that other rows refer to is rejected, as is truncating or dropping a referenced table. Exact duplicate rows are always rejected.

**User Defined Types and Procedures**

`CREATE TYPE` defines a named composite type from a fixed set of typed fields, similar to a PostgreSQL composite type. Composite type columns are stored internally as validated JSON, entered as a JSON object literal, and checked field by field on insert and update, including exact field matching and nested composite types that reference other already defined types. `DROP TYPE` is blocked while the type is in use by a column or referenced by another type. `CREATE PROCEDURE` defines a named, parameterised sequence of SQL statements executed with `CALL`. Procedure bodies are stored as text and are not validated against real tables or columns until they are actually called, matching standard deferred name resolution behaviour. `SET` assignments in `UPDATE` support arithmetic, both self referential (`salary = salary + amount`, resolved per row against the current value) and literal (`salary = 50000 + 1000`, evaluated once at parse time).

**Query System**

- Column and table aliases, `SELECT DISTINCT`, `ORDER BY`, `LIMIT`, `OFFSET`, and `SELECT` without `FROM`
- Expressions: `+ - * / %`, `||`, `CASE`, `COALESCE`, `NULLIF`
- Functions: `UPPER`, `LOWER`, `TRIM`, `LENGTH`, `SUBSTR`, `REPLACE`, `ABS`, `ROUND`, `YEAR`, `MONTH`, `DAY`, `DATE_ADD`, `DATE_DIFF`, `CURRENT_DATE`
- `GROUP BY` and `HAVING` with `COUNT`, `SUM`, `AVG`, `MIN`, `MAX`, including totals over expressions
- Inner, left, right, full and cross joins, with more than two tables
- Scalar, correlated and nested subqueries, and subqueries in `FROM`
- `WITH` and `WITH RECURSIVE`
- Window functions: `ROW_NUMBER`, `RANK`, `DENSE_RANK`, `LAG`, `LEAD`, and totals with `OVER`
- `UNION`, `UNION ALL`, `INTERSECT`, `EXCEPT`
- `CREATE TABLE ... AS` and `INSERT INTO ... SELECT`, all rows or none
- SQL-style `NULL` logic
- `WHERE`: comparisons, `AND`, `OR`, `NOT`, `BETWEEN`, `IN`, `LIKE`, `IS NULL`, and bitwise operators
- Hash joins, B-Tree range scans, composite index lookups and subquery result reuse
- `EXPLAIN ANALYZE` shows the steps taken, row count and time

**Transactions**

- `BEGIN`, `COMMIT`, `ROLLBACK` and savepoints
- Queries see the transaction's own uncommitted changes
- A failed commit applies nothing, and a commit journal undoes one interrupted by a crash
- Separate sessions through `db.session()`, where the first to commit a table wins

**Import, Export and Backup**

- Import JSON, CSV, Excel and Parquet files, with a preview and background loading
- Export query results or the whole database
- Back up and restore data, constraints, indexes, views, types and procedures in one file
- See [Import, Export and Backup](#import-export-and-backup) for details and limits

**Desktop GUI**

- SQL editor with syntax highlighting and `Ctrl+Enter` to run
- `Ctrl+/` to toggle line comments on selected lines
- Run selected text only by highlighting a statement and running it
- Multi-statement execution with `--` comment stripping that leaves `--` inside quoted strings alone
- Query history dropdown, persisted to `data/history.json`
- Results table with row numbers and column headers
- Export query results to CSV, JSON, Excel or Parquet
- Toolbar buttons for Import data, Export database, Backup and Restore
- Bar, line, pie, scatter, and histogram chart tab via matplotlib
- Live ER diagram tab with crow's foot notation and FK relationship lines
- Schema browser with table row counts, column types, and constraint tags (PK, FK, UQ, IDX)
- Schema browser context menu for renaming, truncating, compacting, dropping tables, and creating B-Tree or hash indexes
- Column statistics showing count, nulls, min/max/avg for numeric columns, distinct count for others, and value breakdowns for ENUM columns
- Click a table in the schema browser to load `SELECT * FROM table_name;` into the editor
- Non-modal query plan window for `EXPLAIN`
- Transaction status indicator
- Confirmation dialogs for `DROP TABLE` and `DROP DATABASE`
- Selectable and copyable error and status messages
- Dark Neon theme with `#0f0f0f` background and `#00e599` accent

---

## Architecture

```text
pybase/
├── .github/
│   └── workflows/
│       └── tests.yml
├── core/
│   ├── __init__.py
│   ├── database.py
│   ├── table.py
│   └── transaction.py
├── gui/
│   ├── panels/
│   │   ├── chart.py
│   │   ├── editor.py
│   │   ├── er_diagram.py
│   │   ├── results.py
│   │   └── schema.py
│   ├── widgets/
│   │   ├── import_dialog.py
│   │   ├── import_worker.py
│   │   ├── column_stats_dialog.py
│   │   ├── explain_dialog.py
│   │   ├── font.py
│   │   ├── highlighter.py
│   │   ├── history.py
│   │   └── status_bar.py
│   ├── main_window.py
│   └── main.py
├── query/
│   ├── __init__.py
│   ├── backup.py
│   ├── comments.py
│   ├── exporter.py
│   ├── importer.py
│   ├── engine.py
│   ├── expressions.py
│   ├── select_parser.py
│   ├── where_parser.py
│   ├── write_parser.py
│   ├── dispatch.py
│   ├── executor.py
│   ├── expression.py
│   ├── planner.py
│   ├── sql_parser.py
│   └── utils.py
├── storage/
│   ├── __init__.py
│   ├── btree.py
│   ├── hash_index.py
│   ├── index_manager.py
│   ├── journal.py
│   ├── page.py
│   ├── pager.py
│   ├── schema_manager.py
│   └── serializer.py
├── tests/
│   ├── backup_test.py
│   ├── bulk_test.py
│   ├── cli_parser_test.py
│   ├── comments_test.py
│   ├── export_test.py
│   ├── import_test.py
│   ├── gui_test.py
│   ├── correctness_test.py
│   ├── journal_test.py
│   ├── where_parser_test.py
│   ├── select_parser_test.py
│   ├── write_parser_test.py
│   ├── phase3_expressions_test.py
│   ├── phase4_composing_test.py
│   ├── phase5_advanced_test.py
│   ├── phase6_performance_test.py
│   ├── phase7_transactions_test.py
│   ├── phase_1_test.py
│   ├── phase_2_test.py
│   └── phase_3_test.py
├── __init__.py
├── .gitignore
├── bench.py
├── bench_query.py
├── cli.py
├── CODE_OF_CONDUCT.md
├── CONTRIBUTING.md
├── LICENSE
├── pytest.ini
├── README.md
└── requirements.txt
```

**Layer Responsibilities**

| Layer                       | Responsibility                                                                                                                 |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `cli.py`                    | Read input in a loop and delegate statements to the shared execution layer                                                     |
| `core/database.py`          | Own tables, views, custom types, and procedures; manage transactions and reload state on startup                               |
| `core/table.py`             | Validate and execute row operations, enforce constraints                                                                       |
| `core/transaction.py`       | Buffer changes, savepoints, private reads, conflict checks and commits                                                         |
| `storage/journal.py`        | Undo unfinished commits                                                                                                        |
| `query/engine.py`           | Run `SELECT` queries: joins, grouping, subqueries, CTEs and window functions                                                   |
| `query/*_parser.py`         | Tokenizer-based parsing for `SELECT`, `WHERE` and data changes                                                                 |
| `query/expressions.py`      | Evaluate maths, `CASE` and functions                                                                                           |
| `query/sql_parser.py`       | Parse SQL strings into structured data without database access                                                                 |
| `query/dispatch.py`         | Execute parsed statements against the database; shared by CLI and GUI                                                          |
| `query/expression.py`       | Evaluate WHERE expressions, including comparisons, logical operations, arithmetic, bitwise operations, and subqueries          |
| `query/planner.py`          | Build join plans for supported join types                                                                                      |
| `query/executor.py`         | Execute join plans and produce result rows                                                                                     |
| `query/importer.py`         | Read data files, infer and convert column types, and load tables                                                               |
| `query/exporter.py`         | Write query results or all tables to data files                                                                                |
| `query/backup.py`           | Create, verify and restore database backups                                                                                    |
| `query/comments.py`         | Remove `--` comments without touching quoted strings                                                                           |
| `query/utils.py`            | Provide shared query helpers and aggregate detection                                                                           |
| `storage/page.py`           | Define page-level storage layout and helpers                                                                                   |
| `storage/pager.py`          | Read and write variable length rows, manage tombstones, compaction, and WAL handling                                           |
| `storage/serializer.py`     | Convert rows to variable length binary data and back                                                                           |
| `storage/schema_manager.py` | Persist and load per-table `.schema` JSON files                                                                                |
| `storage/btree.py`          | Provide B-Tree data structures and sorted key-value lookup                                                                     |
| `storage/hash_index.py`     | Provide hash-based equality lookup                                                                                             |
| `storage/index_manager.py`  | Create, rebuild, and query B-Tree, hash, and composite indexes                                                                 |
| `gui/`                      | Provide the PyQt6 desktop interface, including the editor, results, charts, ER diagram, schema browser, and supporting widgets |

---

## Getting Started

### Clone the repository

```bash
git clone https://github.com/JOSIAHTHEPROGRAMMER/pybase.git
cd pybase
```

### Requirements

- Python 3.10+
- PyQt6 (GUI only)
- matplotlib (charts and ER diagram)
- openpyxl (Excel import and export)
- pyarrow (Parquet import and export)
- pytest, pytest-cov, pytest-qt (tests only)

Install the project dependencies:

```bash
pip install -r requirements.txt
```

### Run the CLI

```bash
python cli.py
```

### Run the GUI

```bash
python -m gui.main
```

### Run the tests

```bash
pytest tests/ -v -s
```

Or run individual suites:

```bash
pytest tests/phase_1_test.py -v -s
pytest tests/phase_2_test.py -v -s
pytest tests/phase_3_test.py -v -s
pytest tests/cli_parser_test.py -v -s
pytest tests/gui_test.py -v -s
pytest tests/comments_test.py tests/bulk_test.py -v -s
pytest tests/import_test.py tests/export_test.py tests/backup_test.py -v -s
```

GUI tests use Qt's offscreen platform plugin so they can run without opening a visible window. If they fail to launch in an unfamiliar environment, run with the following environment variable:

```bash
QT_QPA_PLATFORM=offscreen pytest tests/ -v -s
```

`pytest.ini` adds the project root to the import path, so run tests from that folder.

### Time the importer

```bash
python bench.py
python bench_query.py
```

Every test runs in its own temporary folder (`tests/conftest.py`), so tests never touch your `data/` folder. Several suites compare results with Python's `sqlite3`.

## Continuous Integration

PyBase uses GitHub Actions to run its automated test suite through `.github/workflows/tests.yml`.

The workflow runs on:

- Pushes to `main` and `develop`
- Pull requests targeting the repository

**Test matrix**

The workflow runs on `ubuntu-latest` across the following Python versions:

- Python 3.10
- Python 3.11
- Python 3.12
- Python 3.13
- Python 3.14

**Test environment**

- Installs the required system packages for Qt.
- Installs Python dependencies from `requirements.txt`.
- Sets `QT_QPA_PLATFORM=offscreen` for headless GUI testing.
- Runs pytest with coverage enabled for `core`, `query`, and `storage`.
- Requires at least 60% test coverage for the workflow to pass.
- Uploads the generated coverage report as a GitHub Actions artifact.

The workflow provides automated checks across supported Python versions and helps prevent changes from reducing test coverage below the configured threshold.

---

## Supported SQL Syntax

**DDL**

```sql
CREATE TABLE users (id int PRIMARY KEY, name string);

CREATE TABLE employees (
    id int PRIMARY KEY AUTO_INCREMENT,
    name string NOT NULL,
    salary int DEFAULT 50000 CHECK (salary > 0),
    dept_id int REFERENCES departments(id) ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE documents (
    id int PRIMARY KEY,
    title string,
    body text,
    thumbnail blob,
    settings json,
    manifest xml
);

CREATE TABLE orders (
    id int PRIMARY KEY AUTO_INCREMENT,
    status enum(pending,shipped,delivered),
    tracking_id uuid,
    priority tinyint,
    units smallint
);

CREATE TYPE address AS (street varchar(50), city varchar(30), zip varchar(10));
CREATE TYPE contact AS (email varchar(50), home address);

CREATE TABLE people (
    id int PRIMARY KEY AUTO_INCREMENT,
    home_address address,
    info contact
);

DROP TYPE contact;

CREATE PROCEDURE give_raise(emp_id int, amount int) AS BEGIN
UPDATE employees SET salary = salary + amount WHERE id = emp_id;
END;

DROP PROCEDURE give_raise;

ALTER TABLE employees ADD COLUMN bonus int DEFAULT 0;
ALTER TABLE employees DROP COLUMN bonus;
ALTER TABLE employees RENAME COLUMN salary TO pay;

TRUNCATE TABLE employees;
COMPACT TABLE employees;

RENAME TABLE employees TO staff;

CREATE VIEW high_earners AS SELECT name, salary FROM employees WHERE salary > 80000;
CREATE OR REPLACE VIEW high_earners AS SELECT name, salary FROM employees WHERE salary > 70000;
DROP VIEW high_earners;

EXPLAIN SELECT * FROM employees WHERE salary = 80000;
EXPLAIN SELECT dept_id, COUNT(*) FROM employees GROUP BY dept_id;

DROP TABLE users;
CREATE INDEX ON users (id);
CREATE HASH INDEX ON users (id);
CREATE INDEX ON employees (dept_id, salary);
```

**DML**

```sql
INSERT INTO users VALUES (1, 'Alice');
INSERT INTO documents VALUES (1, 'Notes', 'A long body of text with no length limit.', x'48656c6c6f', '{"theme": "dark"}', '<root><item>1</item></root>');
INSERT INTO orders VALUES (NULL, 'pending', '550e8400-e29b-41d4-a716-446655440000', 3, 1200);
INSERT INTO people VALUES (NULL, '{"street": "Main St", "city": "Springfield", "zip": "12345"}', NULL);

SELECT * FROM users;
SELECT DISTINCT dept_id FROM employees;
SELECT name AS employee, salary AS pay FROM employees;

SELECT * FROM employees WHERE id = 1;
SELECT * FROM employees WHERE salary BETWEEN 60000 AND 90000;
SELECT * FROM employees WHERE name LIKE 'A%';
SELECT * FROM employees WHERE dept_id IS NULL;
SELECT * FROM employees WHERE salary + 5000 > 100000;
SELECT * FROM employees WHERE dept_id IN (1, 2, 3);

SELECT dept_id, COUNT(*), COUNT(DISTINCT name), AVG(salary) FROM employees GROUP BY dept_id;
SELECT dept_id, COUNT(*) FROM employees GROUP BY dept_id HAVING COUNT(*) > 1;

SELECT name FROM employees WHERE dept_id IN (SELECT id FROM departments WHERE name = 'Engineering');
SELECT name FROM employees WHERE salary > ANY (SELECT salary FROM employees WHERE dept_id = 3);
SELECT name FROM employees WHERE salary > ALL (SELECT salary FROM employees WHERE dept_id = 3);
SELECT id FROM departments WHERE EXISTS (SELECT id FROM employees WHERE dept_id = 1);

SELECT name FROM departments UNION SELECT name FROM employees;
SELECT dept_id FROM employees WHERE salary > 70000 INTERSECT SELECT dept_id FROM employees WHERE dept_id = 1;
SELECT dept_id FROM employees EXCEPT SELECT dept_id FROM employees WHERE dept_id = 1;

SELECT * FROM employees INNER JOIN departments ON employees.dept_id = departments.id;
SELECT * FROM employees LEFT JOIN departments ON employees.dept_id = departments.id;
SELECT * FROM departments RIGHT JOIN employees ON departments.id = employees.dept_id;
SELECT * FROM employees FULL OUTER JOIN departments ON employees.dept_id = departments.id;
SELECT * FROM departments CROSS JOIN employees;
SELECT * FROM employees AS a INNER JOIN employees AS b ON a.dept_id = b.dept_id;

SELECT * FROM employees ORDER BY dept_id ASC, salary DESC LIMIT 5;

UPDATE employees SET salary = 95000 WHERE id = 1;
UPDATE employees SET salary = salary + 5000 WHERE id = 1;
DELETE FROM employees WHERE id = 1;

CALL give_raise(1, 5000);
```

**Transactions and Savepoints**

```sql
BEGIN;
INSERT INTO users VALUES (3, 'Charlie');
INSERT INTO users VALUES (4, 'Dave');
COMMIT;

BEGIN;
INSERT INTO users VALUES (5, 'Eve');
ROLLBACK;

BEGIN;
INSERT INTO employees VALUES (NULL, 1, 'Alice', 90000);
SAVEPOINT after_alice;
INSERT INTO employees VALUES (NULL, 1, 'Bob', 80000);
ROLLBACK TO SAVEPOINT after_alice;
RELEASE SAVEPOINT after_alice;
COMMIT;
```

**More queries**

```sql
SELECT dept_id, SUM(salary * 2) AS total FROM employees GROUP BY dept_id;
SELECT name FROM employees AS a WHERE salary = (SELECT MAX(salary) FROM employees AS b WHERE b.dept_id = a.dept_id);
SELECT name, RANK() OVER (PARTITION BY dept_id ORDER BY salary DESC) AS place FROM employees;
WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 5) SELECT x FROM n;
CREATE TABLE top_paid AS SELECT id, salary FROM employees WHERE salary > 80000;
EXPLAIN ANALYZE SELECT * FROM employees WHERE salary > 80000;
```

---

## Data Types

| Type                              | Python equivalent                                | Storage size                          |
| --------------------------------- | ------------------------------------------------ | ------------------------------------- |
| `int`                             | `int`                                            | 4 bytes signed                        |
| `bigint`                          | `int`                                            | 8 bytes signed                        |
| `smallint`                        | `int`                                            | 2 bytes signed                        |
| `tinyint`                         | `int`                                            | 1 byte signed                         |
| `float`                           | `float`                                          | 8 bytes IEEE 754 double               |
| `boolean`                         | `bool`                                           | 1 byte                                |
| `string`                          | `str`                                            | 256 bytes fixed width                 |
| `varchar(n)`                      | `str`                                            | n bytes fixed width                   |
| `char(n)`                         | `str`                                            | n bytes fixed width                   |
| `enum(v1,v2,...)`                 | `str`, restricted to the list                    | Fixed width, sized to longest value   |
| `uuid`, `uniqueidentifier`        | `str`, standard UUID format                      | 16 bytes                              |
| `decimal(p,s)`                    | `Decimal`                                        | 8 bytes scaled int64                  |
| `money`                           | `Decimal`                                        | 8 bytes scaled int64                  |
| `date`                            | `date`                                           | 4 bytes signed                        |
| `datetime`                        | `datetime`                                       | 8 bytes signed                        |
| `timestamp`                       | `datetime`                                       | 8 bytes signed                        |
| `time`                            | `time`                                           | 4 bytes signed                        |
| `text`                            | `str`                                            | Variable length, 4 byte length prefix |
| `blob`                            | `bytes`                                          | Variable length, 4 byte length prefix |
| `json`                            | `str`, validated as JSON                         | Variable length, 4 byte length prefix |
| `xml`                             | `str`, validated as XML                          | Variable length, 4 byte length prefix |
| User defined type (`CREATE TYPE`) | `str`, validated field by field against the type | Stored as `json`, variable length     |

`BLOB` values are entered in SQL using hex literal syntax, for example `x'48656c6c6f'`. `JSON`, `XML`, and user defined composite type columns are validated for well formed and, for composite types, structurally correct content on insert and update, and rejected with an error if the content does not match. `ENUM` values must exactly match one of the values declared at `CREATE TABLE` time. `UUID` values must be a valid standard UUID string.

---

## Storage Format

Every row on disk has this structure:

- 1 byte tombstone flag, `0x00` for alive and `0xFF` for deleted
- 4 byte big endian length prefix for the row content
- The row content itself, produced by the serializer

Each column inside the row content has a 1 byte null flag followed by its value bytes. Fixed width types like `int` and `boolean` always occupy the same number of bytes. Variable length types like `text`, `blob`, `json`, and `xml` are stored with their own 4 byte length prefix inside the row content, allowing a single row to mix fixed and variable width columns freely. User defined composite types are stored using the same `json` variable length format, with structural validation applied at the `Table` layer rather than the serializer.

Deletes write the tombstone byte in place at the row's stored offset, which is a constant time operation regardless of table size. `COMPACT TABLE` reclaims space by rewriting the file with only the rows that are still alive.

---

## Constraints

| Constraint              | Behaviour                                                                                              |
| ----------------------- | ------------------------------------------------------------------------------------------------------ |
| `PRIMARY KEY`           | UNIQUE + NOT NULL, single column or composite                                                          |
| `COMPOSITE PRIMARY KEY` | Uniqueness enforced across the combination of columns                                                  |
| `UNIQUE`                | No duplicate values, single column or composite                                                        |
| `NOT NULL`              | Rejects NULL on insert and update                                                                      |
| `DEFAULT`               | Substituted when value is omitted or NULL, quoted values with embedded commas are parsed correctly     |
| `CHECK`                 | Arbitrary comparison evaluated on insert and update                                                    |
| `AUTO_INCREMENT`        | Counter persisted to schema, never reused after restart, never advanced on a failed insert             |
| `FOREIGN KEY`           | Value must exist in referenced table, enforced on insert, update, delete, and commit                   |
| `ON DELETE CASCADE`     | Child rows deleted automatically when parent is deleted                                                |
| `ON UPDATE CASCADE`     | Child FK values updated automatically when parent PK changes                                           |
| `JSON` validity         | Value must parse as well formed JSON                                                                   |
| `XML` validity          | Value must parse as well formed XML                                                                    |
| `ENUM` validity         | Value must exactly match one of the declared allowed values                                            |
| `UUID` validity         | Value must be a valid standard UUID string                                                             |
| Composite type validity | Value must be a JSON object matching the type's fields and field types exactly, including nested types |
| Duplicate rows          | Exact duplicate rows always rejected                                                                   |

---

## Persistence

Each table produces a data file, a schema file, and a write-ahead log (WAL) in the `data/` directory. Views, user defined types, and stored procedures are persisted database-wide rather than per table. The WAL records pending changes for durability and crash recovery; it is replayed on startup before schemas are loaded.

| File                | Contents                                                                                           |
| ------------------- | -------------------------------------------------------------------------------------------------- |
| `table_name.db`     | Variable length binary row data with tombstone flags                                               |
| `table_name.schema` | JSON containing columns, types, constraints, indexes, foreign keys, and the auto increment counter |
| `table_name.wal`    | Append-only log of transactional changes for recovery and replay                                   |
| `views.json`        | JSON containing all database-wide view definitions                                                 |
| `custom_types.json` | JSON containing all database-wide user defined composite type definitions                          |
| `procedures.json`   | JSON containing all database-wide stored procedure definitions and parameter lists                 |

On startup the database scans `data/` for `.schema` files and reloads all tables automatically, rebuilding B-Tree, hash, and composite indexes and restoring all constraint definitions. Views, custom types, and procedures are reloaded from their respective JSON files. Row byte offsets are rebuilt in memory on load so deletes can target exact row positions without a full file scan. `DROP DATABASE` clears all tables, views, custom types, procedures, and query history, both in memory and on disk.

Imports write each table's pages as one batch. To save a copy of the database, see [Backup and restore](#backup-and-restore).

---

## Transactions

- `BEGIN` starts buffering `INSERT`, `UPDATE` and `DELETE`
- Queries inside the transaction read a private temporary copy of the database with the pending changes applied
- `COMMIT` replays every change on a fresh copy first. If one fails, the transaction is cancelled and nothing is applied
- While applying, a journal in `data/.commit_journal/` holds the original table files. An error restores them at once, and a crash restores them at the next startup
- `db.session()` returns another session on the same data. If a table you changed was changed by someone else first, your commit is cancelled with a conflict
- `ROLLBACK`, `SAVEPOINT`, `ROLLBACK TO SAVEPOINT` and `RELEASE SAVEPOINT` work on the buffered changes
- `DROP TABLE` and `DROP DATABASE` are blocked, and nested transactions are not supported

---

## User Defined Types and Stored Procedures

`CREATE TYPE` defines a named composite type made of typed fields. Fields must be a JSON-safe scalar type (`int`, `float`, `boolean`, `string`, `varchar`, `char`, `text`) or another already defined custom type, allowing nested composite types. Columns declared with a custom type are stored internally as `json` and validated field by field, including exact field name matching and recursive validation of nested types, on every insert and update. `DROP TYPE` is refused if the type is currently used by any table column or referenced as a field inside another type.

`CREATE PROCEDURE` defines a named procedure with a typed parameter list and a `BEGIN ... END` body containing one or more SQL statements. The body is stored as text and is not validated against real tables or columns until it is called, matching standard deferred name resolution behaviour used by production databases. `CALL` substitutes each argument for its parameter name across every statement in the body, then executes each statement in order through the same execution layer used for ordinary top-level statements, so any statement type is valid inside a procedure body. A single summary message reports how many statements ran. `DROP PROCEDURE` removes a procedure immediately.

---

## Import, Export and Backup

### Importing

Click **Import data** and choose a `.json`, `.csv`, `.xlsx` or `.parquet` file. A preview opens before anything is written.

- Excel sheets, or JSON shaped like `{"users": [...], "orders": [...]}`, become separate tables that can be ticked individually.
- Rename a table, or pick an existing one to append to.
- For new tables, set column types and an optional primary key. `id` is preselected when its values are complete and unique.
- The first 200 rows can be edited. Edits change what is imported, not the source file.
- New tables skip invalid rows and report them. A repeated or empty primary key stops the import.
- Appending is all or nothing. In files with several tables, parent tables must come before their children.
- Only `.xlsx` is supported for Excel, not `.xls`.

### Exporting

**Export Results** saves the last query result as CSV, JSON, Excel or Parquet. **Export database** saves every table as JSON, Excel, or a zip of CSV or Parquet files. Choose the format under "Save as type".

Exports carry data only. Keys, indexes, views, types and procedures are not included, and column types are inferred again on import. Dates and decimals from JSON return as text, and binary values are written as hex. CSV cannot tell an empty string from NULL. Unzip CSV and Parquet exports before importing them.

### Backup and restore

**Backup** writes one zip holding every table and schema file, plus views, custom types, procedures and a manifest with a SHA-256 checksum per file. **Restore** replaces the current database after confirmation. It verifies the checksums and loads the backup in a temporary folder first, so a damaged backup changes nothing.

Query history is not backed up. A crash during the final folder swap can leave the previous data in a folder ending in `_old`.

### Import performance

Imports buffer pages in memory, write a temporary file, sync it once and swap it in, instead of syncing every row. Measured on one Windows machine with Python 3.12, without a primary key:

| Rows   | Before batching | After batching |
| ------ | --------------- | -------------- |
| 1,000  | 9.88 s          | 0.02 s         |
| 10,000 | 123.56 s        | 0.56 s         |

A primary key adds time on large files because each row is checked against the existing ones.

---

## GUI

```bash
python -m gui.main
```

| Panel          | Description                                                                                                            |
| -------------- | ---------------------------------------------------------------------------------------------------------------------- |
| SQL Editor     | Write and run SQL with syntax highlighting and Ctrl+Enter shortcut                                                     |
| Query History  | Dropdown of previous queries, persisted across sessions                                                                |
| Results Table  | Tabbed panel showing query results with row numbers, exportable to CSV, JSON, Excel or Parquet                         |
| Toolbar        | Show or hide the schema, import data, export the database, back up and restore                                         |
| Chart Tab      | Auto-renders bar, line, pie, scatter, or histogram from SELECT results                                                 |
| ER Diagram Tab | Live entity-relationship diagram with crow's foot FK notation                                                          |
| Schema Browser | All tables, column types, constraint tags, live row counts, right click actions, and column statistics on double click |
| Query Plan     | Non-modal window showing `EXPLAIN` or `EXPLAIN ANALYZE` output                                                         |
| Status Bar     | Indicator when a transaction is active                                                                                 |

Clicking a table in the schema browser loads `SELECT * FROM table_name;` into the editor. Right clicking a table offers refresh, rename, truncate, compact, and drop, with confirmation dialogs on destructive actions. Right clicking or double clicking a column offers index creation and a column statistics window showing count, null count, min/max/avg for numeric columns, distinct count for other types, and a per-value breakdown for `ENUM` columns.

---

## Query performance

`python bench_query.py` on 5,000 rows, measured on one development machine before and after optimisation:

| Operation                      | Before  | After   |
| ------------------------------ | ------- | ------- |
| Correlated subquery            | 36.57 s | 1.48 s  |
| Join                           | 0.745 s | 0.020 s |
| Range filter, 100 runs         | 0.582 s | 0.016 s |
| Bulk insert with a primary key | 0.513 s | 0.038 s |

---

## Known Limitations

**SQL**

- One row per `INSERT`, with a value for every column in order. No column list
- No window frames (`ROWS BETWEEN`). Recursive queries stop after 1,000 steps
- No correlated subqueries in `UPDATE` or `DELETE`
- `ORDER BY` does not accept column positions such as `ORDER BY 1`
- `NULL` sorts last ascending and first descending
- Plain `EXPLAIN` covers simple queries only. Use `EXPLAIN ANALYZE` for the rest, which runs the query
- Exact duplicate rows are rejected, so a query with repeated rows cannot be saved as a table
- `CREATE TABLE ... AS` creates no keys or constraints
- Schema commands such as `CREATE TABLE` are not transactional: `ROLLBACK` does not undo them

**Performance and scale**

- Tables are held in memory
- Indexes speed up filters on single-table queries only, not joins
- Correlated subqueries still run once per distinct outer value
- Single-row inserts check uniqueness by scanning the table
- Reads inside a transaction copy the database, which is slow for large data

**Transactions and concurrency**

- Conflicts are detected per table, and only for tables the transaction changed
- Not thread-safe, and not a full ACID implementation
- The journal protects commits, not every single statement outside a transaction

**Not included**

- Network server, users and permissions, triggers and replication

---

## Contributing

Interested in contributing? Please read the [Contributing Guide](CONTRIBUTING.md) for development setup, coding standards, testing requirements, and the pull request process.
