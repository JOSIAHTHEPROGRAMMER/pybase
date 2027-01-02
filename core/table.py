from contextlib import contextmanager
from storage.pager import Pager
from storage.schema_manager import SchemaManager
from storage.index_manager import IndexManager
from query.expression import Expression
from query.utils import _has_aggregate
from datetime import date, datetime, time
from decimal import Decimal
import os
import json
import xml.etree.ElementTree as ET
import uuid
from query import expressions
from query.importer import convert

class Table:
    SUPPORTED_TYPES = {
        "int":       int,
        "bigint":    int,
        "float":     float,
        "boolean":   bool,
        "string":    str,
        "varchar":   str,
        "char":      str,
        "decimal":  (int, float, Decimal),
        "money":    (int, float, Decimal),
        "date":      date,
        "datetime":  datetime,
        "timestamp": datetime,
        "time":      time,
        "text":      str,
        "blob":      bytes,
        "json":      str,
        "xml":       str,
        "enum":      str,
        "uuid":             str,
        "uniqueidentifier": str,
        "smallint":  int,
        "tinyint":   int,
    }

    def __init__(self, name: str, columns: list[tuple[str, str]],
                 unique_columns: set = None, folder: str = "data"):
        self.name    = name
        self.columns = columns
        self.folder  = folder
        self.schema_manager = SchemaManager(name, folder)
        self.pager          = Pager(name, columns, folder)
        self._validate_schema()
        self.rows, self.row_offsets = self.pager.load_all_rows()
        self.index_manager = IndexManager()
        

        if unique_columns is not None:
            self.unique_columns        = unique_columns
            self.primary_key           = None
            self.composite_primary_key = []
            self.composite_indexes     = []
            self.hash_indexes          = []  # must be before _persist_schema
            self.foreign_keys          = []
            self.not_null_columns      = set()
            self.default_values        = {}
            self.check_constraints     = []
            self.composite_unique      = []
            self.auto_increment        = None
            self.custom_type_columns   = {}
            self._persist_schema()

        else:
            # Reopening existing table
            schema = self.schema_manager.read()
            self.unique_columns        = set(schema.get("unique_columns", []))
            self.primary_key           = schema.get("primary_key", None)
            self.composite_primary_key = schema.get("composite_primary_key", [])
            self.foreign_keys          = schema.get("foreign_keys", [])
            self.not_null_columns      = set(schema.get("not_null_columns", []))
            self.default_values        = schema.get("default_values", {})
            self.check_constraints     = schema.get("check_constraints", [])
            self.composite_unique      = schema.get("composite_unique", [])
            self.auto_increment        = schema.get("auto_increment", None)
            self.composite_indexes = schema.get("composite_indexes", [])
            self.custom_type_columns = schema.get("custom_type_columns", {})

            column_index = self._build_column_index()
            for col in schema.get("indexes", []):
                if col in column_index:
                    self.index_manager.create_index(col)
                    self.index_manager.rebuild(col, self.rows, column_index[col])

            self.hash_indexes = schema.get("hash_indexes", [])

            for col in self.hash_indexes:
                if col in column_index:
                    self.index_manager.create_hash_index(col)
                    self.index_manager.rebuild_hash(col, self.rows, column_index[col])
                    
                    
           
           
            for cols in self.composite_indexes:
                key        = tuple(cols)
                col_idxs   = [column_index[c] for c in cols if c in column_index]
                if len(col_idxs) == len(cols):
                    self.index_manager.create_composite_index(key)
                    self.index_manager.rebuild_composite(key, self.rows, col_idxs)




    def _validate_schema(self):
            """
            Ensure all column types are supported before any operations.
            Fails fast at table creation rather than at insert time.
            """
            for column_name, column_type in self.columns:
                base = column_type.split("(")[0]
                if base not in self.SUPPORTED_TYPES:
                    raise ValueError(
                        f"Unsupported column type '{column_type}' for column '{column_name}'."
                    )
    

    @staticmethod
    def _enum_values(column_type: str) -> list:
        inner = column_type[column_type.index("(") + 1:column_type.index(")")]
        return [v.strip() for v in inner.split(",")]

    def _persist_schema(self):
        """
        Write the current full schema state to disk.
        Called after any constraint or metadata change.
        Centralizes all schema writes through one method.
        """
        schema = self.schema_manager.read() if self.schema_manager.exists() else {}
        self.schema_manager.write(
            self.columns,
            self.unique_columns,
            self.primary_key,
            schema.get("indexes", []),
            self.foreign_keys,
            list(self.not_null_columns),
            self.default_values,
            self.check_constraints,
            self.auto_increment,
            self.composite_primary_key,
            self.composite_unique,
            hash_indexes=self.hash_indexes,
            composite_indexes=self.composite_indexes,
            custom_type_columns=self.custom_type_columns
        )


    def create_composite_index(self, column_names: list):
        col_names = [col[0] for col in self.columns]
        for col in column_names:
            if col not in col_names:
                raise ValueError(f"Column '{col}' does not exist.")

        key = tuple(column_names)
        self.index_manager.create_composite_index(key)

        column_index = self._build_column_index()
        col_indexes  = [column_index[col] for col in column_names]
        self.index_manager.rebuild_composite(key, self.rows, col_indexes)

        if column_names not in self.composite_indexes:
            self.composite_indexes.append(column_names)

        self._persist_schema()
        return f"Composite index created on ({', '.join(column_names)})."




    def create_hash_index(self, column_name: str):
        if column_name not in [col[0] for col in self.columns]:
            raise ValueError(f"Column '{column_name}' does not exist.")

        self.index_manager.create_hash_index(column_name)
        column_index = self._build_column_index()
        self.index_manager.rebuild_hash(column_name, self.rows, column_index[column_name])

        if column_name not in self.hash_indexes:
            self.hash_indexes.append(column_name)

        self._persist_schema()
        return f"Hash index created on '{column_name}'."








    def set_primary_key(self, column_name: str):
        """
        Designate a single column as PRIMARY KEY.
        PRIMARY KEY = UNIQUE + NOT NULL. Only one allowed per table.
        Use set_composite_primary_key for multi-column primary keys.
        Persists updated schema to disk immediately.
        """
        if self.primary_key is not None or self.composite_primary_key:
            raise ValueError(
                f"Table '{self.name}' already has a primary key."
            )

        if column_name not in [col[0] for col in self.columns]:
            raise ValueError(f"Column '{column_name}' does not exist.")

        self.unique_columns.add(column_name)
        self.not_null_columns.add(column_name)
        self.primary_key = column_name
        self._persist_schema()

    def set_composite_primary_key(self, column_names: list):
        """
        Designate multiple columns together as a composite PRIMARY KEY.
        All columns in the composite key are implicitly NOT NULL.
        The combination of values must be unique across all rows.
        Persists updated schema to disk immediately.
        """
        if self.primary_key is not None or self.composite_primary_key:
            raise ValueError(
                f"Table '{self.name}' already has a primary key."
            )

        col_names = [col[0] for col in self.columns]
        for col in column_names:
            if col not in col_names:
                raise ValueError(f"Column '{col}' does not exist.")
            self.not_null_columns.add(col)

        self.composite_primary_key = column_names
        self._persist_schema()

    def add_unique_constraint(self, column_name: str):
        """
        Add a single-column UNIQUE constraint.
        Persists updated schema to disk immediately.
        """
        if column_name not in [col[0] for col in self.columns]:
            raise ValueError(f"Column '{column_name}' does not exist.")

        self.unique_columns.add(column_name)
        self._persist_schema()

    def add_composite_unique(self, column_names: list):
        """
        Add a composite UNIQUE constraint spanning multiple columns.
        The combination of values across those columns must be unique.
        Persists updated schema to disk immediately.
        """
        col_names = [col[0] for col in self.columns]
        for col in column_names:
            if col not in col_names:
                raise ValueError(f"Column '{col}' does not exist.")

        self.composite_unique.append(column_names)
        self._persist_schema()

    def add_not_null_constraint(self, column_name: str):
        """
        Mark a column as NOT NULL.
        Raises if any existing row has NULL in that column.
        Persists updated schema to disk immediately.
        """
        if column_name not in [col[0] for col in self.columns]:
            raise ValueError(f"Column '{column_name}' does not exist.")

        col_idx = self._build_column_index()[column_name]
        for row in self.rows:
            if row[col_idx] is None:
                raise ValueError(
                    f"Cannot add NOT NULL to '{column_name}': "
                    f"existing rows contain NULL values."
                )

        self.not_null_columns.add(column_name)
        self._persist_schema()


    def register_custom_type_column(self, column_name: str, type_name: str):
        """
        Mark a column as backed by a registered composite type.
        Column is physically stored as json, this dict tracks the
        original type name for validation on insert and update.
        """
        self.custom_type_columns[column_name] = type_name
        self._persist_schema()

    def set_default_value(self, column_name: str, value):
        """
        Set a default value for a column.
        Used when INSERT omits that column or passes NULL.
        Persists updated schema to disk immediately.
        """
        if column_name not in [col[0] for col in self.columns]:
            raise ValueError(f"Column '{column_name}' does not exist.")

        self.default_values[column_name] = value
        self._persist_schema()

    def add_check_constraint(self, column_name: str, op: str, value):
        """
        Add a CHECK constraint to a column.
        Evaluated on every insert and update.
        Persists updated schema to disk immediately.
        """
        if column_name not in [col[0] for col in self.columns]:
            raise ValueError(f"Column '{column_name}' does not exist.")

        constraint = {"column": column_name, "op": op, "value": value}
        self.check_constraints.append(constraint)
        self._persist_schema()

    def set_auto_increment(self, column_name: str, start: int = 1):
        """
        Enable AUTO_INCREMENT on an int or bigint PRIMARY KEY column.
        Counter is persisted to schema so values are never reused after restart.
        Persists updated schema to disk immediately.
        """
        col_names = [col[0] for col in self.columns]
        col_types = {name: ctype for name, ctype in self.columns}

        if column_name not in col_names:
            raise ValueError(f"Column '{column_name}' does not exist.")

        if col_types[column_name] not in ("int", "bigint"):
            raise ValueError(
                f"AUTO_INCREMENT only supported on int or bigint columns, "
                f"got '{col_types[column_name]}'."
            )

        if column_name != self.primary_key:
            raise ValueError(
                "AUTO_INCREMENT only supported on PRIMARY KEY columns."
            )

        if self.rows:
            col_idx  = self._build_column_index()[column_name]
            max_val  = max(row[col_idx] for row in self.rows)
            next_val = max(start, max_val + 1)
        else:
            next_val = start

        self.auto_increment = {"column": column_name, "next_value": next_val}
        self._persist_schema()

    def _peek_next_auto_increment(self) -> int:
        """
        Return the next AUTO_INCREMENT value without consuming it.
        Used to inject a candidate value before validation runs.
        """
        return self.auto_increment["next_value"]

    def _advance_auto_increment(self, value: int):
        """
        Move the counter past a stored value, whether it was generated or
        typed in. It never moves backwards, so values are not reused.
        """
        if value >= self.auto_increment["next_value"]:
            self.auto_increment["next_value"] = value + 1
            self._persist_schema()


    def add_foreign_key(self, column_name: str, ref_table: str,
                        ref_column: str, on_delete: str = None,
                        on_update: str = None):
        """
        Register a foreign key constraint on a column.

        column_name: column in this table holding the FK value
        ref_table:   name of the referenced table
        ref_column:  column in the referenced table being pointed to
        on_delete:   CASCADE or None — delete this row when parent is deleted
        on_update:   CASCADE or None — update this value when parent PK changes

        Persists the FK definition to schema immediately.
        """
        col_names = [col[0] for col in self.columns]
        if column_name not in col_names:
            raise ValueError(f"Column '{column_name}' does not exist.")

        fk = {
            "column":     column_name,
            "ref_table":  ref_table,
            "ref_column": ref_column,
            "on_delete":  on_delete,
            "on_update":  on_update,
        }

        self.foreign_keys.append(fk)
        self._persist_schema()

    def _build_column_index(self) -> dict:
        """
        Build a name to position map for the current schema.
        Used by insert, select, delete, update to avoid repeated enumeration.
        """
        return {name: i for i, (name, _) in enumerate(self.columns)}

    def _matches_conditions(self, row: list, conditions: list,
                            column_index: dict) -> bool:
        """
        Evaluate all conditions against a row using the Expression evaluator.
        All conditions must be satisfied (AND logic at the top level).
        OR logic is handled inside individual condition dicts.
        """
        for condition in conditions:
            if not Expression.evaluate(condition, row, column_index):
                return False
        return True

    def _validate_not_null(self, row: list):
        """
        Enforce NOT NULL constraints on a row before insert or update.
        Raises ValueError if any NOT NULL column contains None.
        """
        column_index = self._build_column_index()
        for col in self.not_null_columns:
            if col in column_index:
                if row[column_index[col]] is None:
                    raise ValueError(f"Column '{col}' cannot be NULL.")

    def _validate_check_constraints(self, row: list):
        """
        Enforce all CHECK constraints on a row before insert or update.
        Raises ValueError if any constraint is violated.
        """
        column_index = self._build_column_index()

        for constraint in self.check_constraints:
            col   = constraint["column"]
            op    = constraint["op"]
            value = constraint["value"]

            if col not in column_index:
                continue

            cell   = row[column_index[col]]
            if cell is None:
                continue  # SQL: an unknown CHECK result passes
            passed = False

            if op == ">"  and cell > value:  passed = True
            if op == ">=" and cell >= value: passed = True
            if op == "<"  and cell < value:  passed = True
            if op == "<=" and cell <= value: passed = True
            if op == "="  and cell == value: passed = True
            if op == "!=" and cell != value: passed = True

            if not passed:
                raise ValueError(
                    f"CHECK constraint violated: '{col}' {op} {value!r} "
                    f"(got {cell!r})."
                )

    def _validate_composite_primary_key(self, row: list):
        """
        Enforce composite PRIMARY KEY uniqueness on insert.
        The combination of values across all key columns must be unique.
        Raises ValueError if a duplicate composite key is found.
        """
        if not self.composite_primary_key:
            return

        column_index = self._build_column_index()
        key_values   = tuple(row[column_index[col]] for col in self.composite_primary_key)

        for existing_row in self.rows:
            existing_key = tuple(
                existing_row[column_index[col]]
                for col in self.composite_primary_key
            )
            if existing_key == key_values:
                raise ValueError(
                    f"Duplicate composite PRIMARY KEY: "
                    f"{dict(zip(self.composite_primary_key, key_values))}."
                )

    def _validate_composite_unique(self, row: list, exclude_row: list = None):
        """
        Enforce all composite UNIQUE constraints on a row.
        Each constraint is a list of column names whose combined values must be unique.
        exclude_row is the original row being updated, excluded from duplicate check.
        Raises ValueError if any composite unique constraint is violated.
        """
        if not self.composite_unique:
            return

        column_index = self._build_column_index()

        for key_cols in self.composite_unique:
            key_values = tuple(row[column_index[col]] for col in key_cols)

            for existing_row in self.rows:
                if exclude_row is not None and existing_row == exclude_row:
                    continue
                existing_key = tuple(
                    existing_row[column_index[col]] for col in key_cols
                )
                if existing_key == key_values:
                    raise ValueError(
                        f"Duplicate value for composite UNIQUE "
                        f"({', '.join(key_cols)}): {key_values}."
                    )

    def _validate_foreign_keys(self, row: list, db):
        """
        Check that all FK values in a row exist in their referenced tables.
        Called on insert and update before writing anything.
        Raises ValueError if a referenced value does not exist.
        db is passed in so we can look up other tables.
        """
        if not self.foreign_keys or db is None:
            return

        column_index = self._build_column_index()

        for fk in self.foreign_keys:
            col      = fk["column"]
            ref_name = fk["ref_table"]
            ref_col  = fk["ref_column"]

            if col not in column_index:
                continue

            value = row[column_index[col]]

            if ref_name not in db.tables:
                raise ValueError(
                    f"Referenced table '{ref_name}' does not exist."
                )

            ref_table     = db.tables[ref_name]
            ref_col_index = ref_table._build_column_index()

            if ref_col not in ref_col_index:
                raise ValueError(
                    f"Referenced column '{ref_col}' does not exist "
                    f"in table '{ref_name}'."
                )

            ref_idx = ref_col_index[ref_col]
            exists  = any(
                existing_row[ref_idx] == value
                for existing_row in ref_table.rows
            )

            if not exists:
                raise ValueError(
                    f"Foreign key violation: '{col}' value {value!r} "
                    f"does not exist in '{ref_name}.{ref_col}'."
                )

    def _referencing_keys(self, db):
        """Every (child_table, fk) whose foreign key points at this table."""
        return [(child, fk) for child in db.tables.values()
                for fk in child.foreign_keys if fk["ref_table"] == self.name]

    def _check_delete_allowed(self, doomed_rows: list, db):
        """
        Raise, before anything is written, if deleting these rows would leave
        another row pointing at nothing. Rows that ON DELETE CASCADE will
        remove are followed, so a restriction further down is found too.
        """
        doomed = {self.name: {id(row): row for row in doomed_rows}}
        queue = [(self, doomed_rows)]

        while queue:
            parent, rows = queue.pop()
            for child, fk in parent._referencing_keys(db):
                if fk.get("on_delete") != "CASCADE":
                    continue
                ref_idx = parent._build_column_index()[fk["ref_column"]]
                fk_idx = child._build_column_index()[fk["column"]]
                values = {row[ref_idx] for row in rows} - {None}
                seen = doomed.setdefault(child.name, {})
                found = [row for row in child.rows
                         if row[fk_idx] in values and id(row) not in seen]
                if found:
                    seen.update((id(row), row) for row in found)
                    queue.append((child, found))

        for name, rows in doomed.items():
            parent = db.tables[name]
            for child, fk in parent._referencing_keys(db):
                if fk.get("on_delete") == "CASCADE":
                    continue
                ref_idx = parent._build_column_index()[fk["ref_column"]]
                fk_idx = child._build_column_index()[fk["column"]]
                gone = {row[ref_idx] for row in rows.values()} - {None}
                gone -= {row[ref_idx] for row in parent.rows if id(row) not in rows}
                leaving = doomed.get(child.name, {})
                for row in child.rows:
                    if row[fk_idx] in gone and id(row) not in leaving:
                        raise ValueError(
                            f"Foreign key violation: cannot delete from '{name}': "
                            f"'{child.name}.{fk['column']}' still refers to "
                            f"{fk['ref_column']} {row[fk_idx]!r}."
                        )

    def _check_key_change_allowed(self, column: str, old_values: set, db, seen=None):
        """
        Raise if changing these key values would strand rows that have no
        ON UPDATE CASCADE, here or further down a chain of cascades.
        """
        seen = set() if seen is None else seen
        if (self.name, column) in seen:
            return
        seen.add((self.name, column))

        for child, fk in self._referencing_keys(db):
            if fk["ref_column"] != column:
                continue
            fk_idx = child._build_column_index()[fk["column"]]
            used = {row[fk_idx] for row in child.rows} & old_values
            if not used:
                continue
            if fk.get("on_update") != "CASCADE":
                raise ValueError(
                    f"Foreign key violation: cannot change '{self.name}.{column}': "
                    f"'{child.name}.{fk['column']}' still refers to "
                    f"{next(iter(used))!r}."
                )
            child._check_key_change_allowed(fk["column"], used, db, seen)

    def _apply_cascade_delete(self, deleted_rows: list, db):
        """
        After rows are deleted from this table, find all child tables
        that have ON DELETE CASCADE FK references to this table and
        delete the corresponding child rows automatically.
        db is needed to look up other tables.
        """
        if db is None:
            return

        for child_table in db.tables.values():
            for fk in child_table.foreign_keys:
                if (
                    fk["ref_table"] == self.name
                    and fk.get("on_delete") == "CASCADE"
                ):
                    ref_col = fk["ref_column"]
                    fk_col  = fk["column"]

                    col_idx     = self._build_column_index().get(ref_col)
                    fk_col_idx  = child_table._build_column_index().get(fk_col)

                    if col_idx is None or fk_col_idx is None:
                        continue

                    deleted_values = {row[col_idx] for row in deleted_rows}

                    child_conditions = [{
                        "type":   "in",
                        "column": fk_col,
                        "values": list(deleted_values)
                    }]

                    child_table.delete(child_conditions, db=db, checked=True)

    def _apply_cascade_update(self, old_rows: list, new_rows: list, db):
        """
        After rows are updated in this table, find all child tables
        that have ON UPDATE CASCADE FK references to this table and
        update the FK values in matching child rows automatically.
        db is needed to look up other tables.
        """
        if db is None:
            return

        for child_table in db.tables.values():
            for fk in child_table.foreign_keys:
                if (
                    fk["ref_table"] == self.name
                    and fk.get("on_update") == "CASCADE"
                ):
                    ref_col    = fk["ref_column"]
                    fk_col     = fk["column"]
                    col_idx    = self._build_column_index().get(ref_col)
                    fk_col_idx = child_table._build_column_index().get(fk_col)

                    if col_idx is None or fk_col_idx is None:
                        continue

                    for old_row, new_row in zip(old_rows, new_rows):
                        old_val = old_row[col_idx]
                        new_val = new_row[col_idx]

                        if old_val == new_val:
                            continue

                        child_conditions = [{
                            "type":   "simple",
                            "column": fk_col,
                            "op":     "=",
                            "value":  old_val
                        }]

                        child_table.update(
                            [(fk_col, new_val)],
                            child_conditions,
                            db=db
                        )

    def create_index(self, column_name: str):
        """
        Build a B-Tree index on a column.
        Populates index from existing rows then persists to schema.
        Future inserts, deletes, and updates maintain the index automatically.
        Returns a message string so the caller decides whether to print it.
        """
        if column_name not in [col[0] for col in self.columns]:
            raise ValueError(f"Column '{column_name}' does not exist.")

        column_index = self._build_column_index()
        col_idx      = column_index[column_name]

        self.index_manager.create_index(column_name)
        self.index_manager.rebuild(column_name, self.rows, col_idx)

        schema  = self.schema_manager.read()
        indexes = schema.get("indexes", [])

        if column_name not in indexes:
            indexes.append(column_name)

        self.schema_manager.write(
            self.columns,
            self.unique_columns,
            self.primary_key,
            indexes,
            self.foreign_keys,
            list(self.not_null_columns),
            self.default_values,
            self.check_constraints,
            self.auto_increment,
            self.composite_primary_key,
            self.composite_unique
        )

        return f"Index created on '{column_name}'."



    def alter_add_column(self, column_name: str, column_type: str, default=None):
        # reject if column already exists
        if column_name in [col[0] for col in self.columns]:
            raise ValueError(f"Column '{column_name}' already exists.")

        base = column_type.split("(")[0]
        if base not in self.SUPPORTED_TYPES:
            raise ValueError(f"Unsupported type '{column_type}'.")

        self.columns.append((column_name, column_type))

        if default is not None:
            self.default_values[column_name] = default

        # rewrite all rows with the new column appended, using default or None
        new_rows = [list(row) + [default] for row in self.rows]
        self.rows = new_rows
        self.pager.columns = self.columns
        self.pager.rewrite_all_rows(self.rows)
        _, self.row_offsets = self.pager.load_all_rows()
        self._persist_schema()




    def alter_drop_column(self, column_name: str):
        col_names = [col[0] for col in self.columns]
        if column_name not in col_names:
            raise ValueError(f"Column '{column_name}' does not exist.")

        if column_name == self.primary_key:
            raise ValueError("Cannot drop the PRIMARY KEY column.")

        if column_name in self.composite_primary_key:
            raise ValueError("Cannot drop a column that is part of a composite PRIMARY KEY.")

        drop_idx = col_names.index(column_name)

        # remove column from schema
        self.columns = [col for col in self.columns if col[0] != column_name]
        self.unique_columns.discard(column_name)
        self.not_null_columns.discard(column_name)
        self.default_values.pop(column_name, None)
        self.check_constraints = [cc for cc in self.check_constraints if cc["column"] != column_name]
        self.foreign_keys = [fk for fk in self.foreign_keys if fk["column"] != column_name]

        # rewrite rows without the dropped column
        new_rows = [list(row[:drop_idx]) + list(row[drop_idx + 1:]) for row in self.rows]
        self.rows = new_rows
        self.pager.columns = self.columns
        self.pager.rewrite_all_rows(self.rows)
        _, self.row_offsets = self.pager.load_all_rows()
        self._persist_schema()



    def alter_rename_column(self, old_name: str, new_name: str):
        col_names = [col[0] for col in self.columns]
        if old_name not in col_names:
            raise ValueError(f"Column '{old_name}' does not exist.")
        if new_name in col_names:
            raise ValueError(f"Column '{new_name}' already exists.")

        # update columns list
        self.columns = [
            (new_name, ctype) if cname == old_name else (cname, ctype)
            for cname, ctype in self.columns
        ]

        # update all constraint references
        if self.primary_key == old_name:
            self.primary_key = new_name
        self.unique_columns = {new_name if c == old_name else c for c in self.unique_columns}
        self.not_null_columns = {new_name if c == old_name else c for c in self.not_null_columns}
        self.composite_primary_key = [new_name if c == old_name else c for c in self.composite_primary_key]
        self.composite_unique = [[new_name if c == old_name else c for c in group] for group in self.composite_unique]

        if old_name in self.default_values:
            self.default_values[new_name] = self.default_values.pop(old_name)

        self.check_constraints = [
            {**cc, "column": new_name} if cc["column"] == old_name else cc
            for cc in self.check_constraints
        ]
        self.foreign_keys = [
            {**fk, "column": new_name} if fk["column"] == old_name else fk
            for fk in self.foreign_keys
        ]

        # no row rewrite needed, data is unchanged
        self._persist_schema()


    def truncate(self):
        # wipe all rows from memory and disk, keep schema intact
        self.rows = []
        self.row_offsets = []
        self.pager.rewrite_all_rows([])

        # reset auto increment counter
        if self.auto_increment is not None:
            self.auto_increment["next_value"] = 1
            self._persist_schema()

        # rebuild indexes as empty
        column_index = self._build_column_index()
        for col in self.index_manager.indexes:
            self.index_manager.rebuild(col, self.rows, column_index[col])




    def rename(self, new_name: str):
        
        old_db_path     = self.pager.file_path
        old_schema_path = self.schema_manager.schema_path
        old_idx_path    = self.pager.idx_path
        old_wal_path    = self.pager.wal_path

        new_db_path     = os.path.join(self.folder, f"{new_name}.db")
        new_schema_path = os.path.join(self.folder, f"{new_name}.schema")
        new_idx_path    = os.path.join(self.folder, f"{new_name}.idx")
        new_wal_path    = os.path.join(self.folder, f"{new_name}.wal")

        os.rename(old_db_path, new_db_path)
        os.rename(old_schema_path, new_schema_path)

        if os.path.exists(old_idx_path):
            os.rename(old_idx_path, new_idx_path)

        if os.path.exists(old_wal_path):
            os.rename(old_wal_path, new_wal_path)

        # update in-memory references
        self.name = new_name
        self.pager.table_name = new_name
        self.pager.file_path  = new_db_path
        self.pager.idx_path   = new_idx_path
        self.pager.wal_path   = new_wal_path
        self.schema_manager.table_name  = new_name
        self.schema_manager.schema_path = new_schema_path




    def column_stats(self, column_name: str) -> dict:
            """
            Compute summary statistics for a single column.
            Numeric types get count, nulls, min, max, avg.
            All other types get count, nulls, distinct count.
            Enum columns additionally get a value frequency breakdown.
            """
            col_names = [col[0] for col in self.columns]
            if column_name not in col_names:
                raise ValueError(f"Column '{column_name}' does not exist.")

            column_index = self._build_column_index()
            idx          = column_index[column_name]
            column_type  = dict(self.columns)[column_name]
            base_type    = column_type.split("(")[0]

            values      = [row[idx] for row in self.rows]
            non_null    = [v for v in values if v is not None]
            null_count  = len(values) - len(non_null)

            stats = {
                "column": column_name,
                "type":   column_type,
                "count":  len(values),
                "nulls":  null_count,
            }

            numeric_types = ("int", "bigint", "float", "decimal", "money", "smallint", "tinyint")

            if base_type in numeric_types:
                if non_null:
                    stats["min"] = min(non_null)
                    stats["max"] = max(non_null)
                    stats["avg"] = sum(non_null) / len(non_null)
                else:
                    stats["min"] = None
                    stats["max"] = None
                    stats["avg"] = None
            else:
                stats["distinct"] = len(set(non_null))

                if base_type == "enum":
                    allowed = self._enum_values(column_type)
                    counts  = {val: 0 for val in allowed}
                    for v in non_null:
                        if v in counts:
                            counts[v] += 1
                    stats["value_counts"] = counts

            return stats







    def explain(self, selected_columns, conditions, order_by, group_by, join, alias_map):
        lines = []

        if join:
            lines.append(f"JOIN {join['join_type']} between '{join['left_table']}' and '{join['right_table']}'")
            lines.append(f"ON {join['on_left']} = {join['on_right']}")
            lines.append("Strategy: nested loop join")
        else:
            lines.append(f"Table: '{self.name}'")


        eligible = (
                        len(conditions) == 1
                        and conditions[0].get("type") == "simple"
                        and conditions[0].get("op") == "="
                    )
        cond_col = conditions[0].get("column", "").split(".")[-1] if eligible else None

        if eligible and self.index_manager.has_hash_index(cond_col):
            lines.append(f"Hash index scan on '{conditions[0]['column']}'")
        elif eligible and self.index_manager.has_index(cond_col):
            lines.append(f"Index scan on '{conditions[0]['column']}'")
        elif conditions:
            lines.append("Full table scan with WHERE filter")
        else:
            lines.append("Full table scan")

        if group_by:
            lines.append(f"GROUP BY: {', '.join(group_by)}")

        
        if _has_aggregate(selected_columns):
            aggs = [col for col in selected_columns if "(" in col]
            lines.append(f"Aggregates: {', '.join(aggs)}")

        if order_by:
            order_str = ", ".join(f"{col} {dir}" for col, dir in order_by)
            lines.append(f"ORDER BY: {order_str}")

        if selected_columns != ["*"]:
            lines.append(f"Projection: {', '.join(selected_columns)}")
        else:
            lines.append("Projection: all columns")

        return "\n".join(lines)









    @contextmanager
    def bulk(self):
        """
        Load many rows: pages are written once, and duplicate checks use sets.
        Only inserts may happen inside.
        """
        columns = [name for name, _ in self.columns]
        self._seen = {col: {r[columns.index(col)] for r in self.rows}
                      for col in self.unique_columns}
        self._seen[None] = {tuple(r) for r in self.rows}
        try:
            with self.pager.batch():
                yield
        finally:
            self._seen = None

    _seen = None

    def insert(self, row: list, db=None):
        """
        Validate and insert a new row into the table.
 
        Steps in order:
        1. Handle AUTO_INCREMENT injection if PK column is omitted
        2. Apply DEFAULT values for any missing or None columns
        3. Validate column count
        4. Validate types
        5. Enforce NOT NULL constraints
        6. Enforce single column PK not null
        7. Reject exact duplicate rows
        8. Enforce single-column UNIQUE constraints
        9. Enforce composite PRIMARY KEY uniqueness
        10. Enforce composite UNIQUE constraints
        11. Validate CHECK constraints
        12. Validate FK constraints
        13. Append to rows and persist to disk
        14. Update all active indexes
        """

        column_index = self._build_column_index()
 
        # AUTO_INCREMENT: inject next value if PK column is omitted
        if self.auto_increment is not None:
            ai_col = self.auto_increment["column"]
            ai_idx = column_index[ai_col]
 
            if len(row) == len(self.columns) - 1:
                next_val = self._peek_next_auto_increment()
                row = list(row[:ai_idx]) + [next_val] + list(row[ai_idx:])
            elif len(row) == len(self.columns) and row[ai_idx] is None:
                next_val = self._peek_next_auto_increment()
                row = list(row)
                row[ai_idx] = next_val
 
        # Apply DEFAULT values for columns that are None and have a default
        row = list(row)
        for col_name, _ in self.columns:
            idx = column_index[col_name]
            if idx < len(row) and row[idx] is None and col_name in self.default_values:
                row[idx] = self.default_values[col_name]

        if len(row) != len(self.columns):
            raise ValueError(
                f"Expected {len(self.columns)} values, got {len(row)}."
            )

        for col_name, col_type in self.columns:
            idx = column_index[col_name]
            if idx < len(row) and row[idx] is not None:
                base = col_type.split("(")[0]
                if base == "decimal" and not isinstance(row[idx], Decimal):
                  
                    scale = int(col_type[col_type.index(",")+1:col_type.index(")")])
                    quantizer = Decimal(10) ** -scale
                    row[idx] = Decimal(str(row[idx])).quantize(quantizer)
                elif base == "money" and not isinstance(row[idx], Decimal):
                    row[idx] = Decimal(str(row[idx])).quantize(Decimal("0.01"))
 
        for value, (column_name, column_type) in zip(row, self.columns):
            base_type = column_type.split("(")[0]
            expected_python_type = self.SUPPORTED_TYPES.get(base_type)
            if expected_python_type and value is not None and not isinstance(value, expected_python_type):       raise TypeError(
                    f"Column '{column_name}' expects type '{column_type}', "
                    f"but got '{type(value).__name__}'."
                )
            if value is not None and base_type == "json":
                try:
                    json.loads(value)
                except (json.JSONDecodeError, TypeError):
                    raise ValueError(
                        f"Column '{column_name}' expects valid JSON, got {value!r}."
                    )


            if value is not None and column_name in self.custom_type_columns and db is not None:
                db.validate_composite_value(
                    self.custom_type_columns[column_name], json.loads(value)
                )

            if value is not None and base_type == "xml":
                try:
                    ET.fromstring(value)
                except ET.ParseError:
                    raise ValueError(
                        f"Column '{column_name}' expects valid XML, got {value!r}."
                    )
                
            if value is not None and base_type == "smallint" and not (-32768 <= value <= 32767):
                raise ValueError(f"Value {value} out of range for smallint.")
            if value is not None and base_type == "tinyint" and not (-128 <= value <= 127):
                raise ValueError(f"Value {value} out of range for tinyint.")
                
            
            if value is not None and base_type == "enum":
                allowed = self._enum_values(column_type)
                if value not in allowed:
                    raise ValueError(
                        f"Column '{column_name}' expects one of {allowed}, got {value!r}."
                    )
                
            if value is not None and base_type in ("uuid", "uniqueidentifier"):
                try:
                    uuid.UUID(value)
                except (ValueError, AttributeError, TypeError):
                    raise ValueError(
                        f"Column '{column_name}' expects a valid UUID, got {value!r}."
                    )
        
        self._validate_not_null(row)
 
        if self.primary_key is not None:
            pk_index = column_index[self.primary_key]
            if row[pk_index] is None:
                raise ValueError(
                    f"PRIMARY KEY column '{self.primary_key}' cannot be NULL."
                )
 
        seen = self._seen
        if (tuple(row) in seen[None]) if seen else (row in self.rows):
            raise ValueError("Duplicate row insertion is not allowed.")
 
        for unique_col in self.unique_columns:
            idx = column_index[unique_col]
            existing = (seen[unique_col] if seen else
                        (existing_row[idx] for existing_row in self.rows))
            if (row[idx] in existing if seen
                    else any(v == row[idx] for v in existing)):
                raise ValueError(
                    f"Duplicate value for UNIQUE column '{unique_col}'.")

        self._validate_composite_primary_key(row)
        self._validate_composite_unique(row)
        self._validate_check_constraints(row)
        self._validate_foreign_keys(row, db)

        if self.auto_increment is not None:
            self._advance_auto_increment(row[column_index[self.auto_increment["column"]]])
 
        
        page_num, slot_offset = self.pager.append_row(row)
        self.rows.append(row)
        if seen:
            seen[None].add(tuple(row))
            for col in self.unique_columns:
                seen[col].add(row[column_index[col]])
        self.row_offsets.append((page_num, slot_offset))

        for col in self.index_manager.indexes:
            if isinstance(col, str):
                self.index_manager.index_row(col, row[column_index[col]], row)

        for cols in self.composite_indexes:
            key      = tuple(cols)
            col_idxs = [column_index[c] for c in cols]
            val      = tuple(row[i] for i in col_idxs)
            self.index_manager.indexes[key].insert(val, row)

        for col in self.hash_indexes:
            self.index_manager.hash_indexes[col].insert(row[column_index[col]], row)



    def select_all(self):
            """
            Reload all rows fresh from disk and return them.
            Useful for debugging or verifying persistence directly.
            """
            self.rows, self.row_offsets = self.pager.load_all_rows()
            return self.rows

    def select_where(self, column_name: str, value):
        """
        Simple equality filter on a single column.
        Kept for backwards compatibility, select_advanced is preferred.
        """
        if column_name not in [col[0] for col in self.columns]:
            raise ValueError(f"Column '{column_name}' does not exist.")

        column_index = next(
            i for i, (name, _) in enumerate(self.columns)
            if name == column_name
        )

        return [row for row in self.rows if row[column_index] == value]
    


    def select_advanced(self, selected_columns: list, conditions: list,
                        order_by: tuple = None, limit: int = None, distinct: bool = False):
        """
        Full SELECT with column projection, WHERE filtering, ORDER BY, and LIMIT.

        selected_columns: ["*"] for all, or list of column name strings
        conditions:       list of condition dicts for Expression.evaluate
        order_by:         (column_name, direction) e.g. ("id", "ASC") or None
        limit:            max number of rows to return, or None for all

        Uses B-Tree index for single equality conditions on indexed columns.
        Falls back to full table scan for all other cases.
        LIMIT applied last after filtering, ordering, and projection.




        """

        if selected_columns != ["*"]:
            for col in selected_columns:
                bare = col.split(".")[-1]

                if "(" not in col and bare not in [c[0] for c in self.columns]:
                    raise ValueError(f"Column '{col}' does not exist.")


        column_index = self._build_column_index()

        for condition in conditions:
            if condition.get("type") == "simple":
                cond_col = condition["column"].split(".")[-1]

                if cond_col not in column_index:
                    raise ValueError(
                        f"Column '{condition['column']}' does not exist."
                    )

        if order_by:
            for order_col, order_dir in order_by:
                order_col = order_col.split(".")[-1]

                if order_col not in column_index:
                    raise ValueError(f"Column '{order_col}' does not exist.")

                if order_dir not in ("ASC", "DESC"):
                    raise ValueError("ORDER BY direction must be ASC or DESC.")

        if limit is not None and (not isinstance(limit, int) or limit < 1):
            raise ValueError("LIMIT must be a positive integer.")

        # check if all equality conditions match a composite index
        filtered_rows = None

        if len(conditions) >= 2:
            eq_cols = {c["column"]: c["value"] for c in conditions
                       if c.get("type") == "simple" and c.get("op") == "="}
            for cols in self.composite_indexes:
                key = tuple(cols)
                if all(c in eq_cols for c in cols):
                    val           = tuple(eq_cols[c] for c in cols)
                    filtered_rows = self.index_manager.indexes[key].search(val) or []
                    break

        if filtered_rows is None:
            if (
                len(conditions) == 1
                and conditions[0].get("type") == "simple"
                and conditions[0].get("op") == "="
                and not conditions[0].get("value_is_name")
                and conditions[0].get("value") is not None
            ):
                col = conditions[0]["column"].split(".")[-1]
                val = conditions[0]["value"]
                if self.index_manager.has_hash_index(col):
                    filtered_rows = self.index_manager.search_hash(col, val) or []
                elif self.index_manager.has_index(col):
                    filtered_rows = self.index_manager.search(col, val) or []

            if filtered_rows is None:
                filtered_rows = [
                    row for row in self.rows
                    if self._matches_conditions(row, conditions, column_index)
                ]

        if order_by:
            filtered_rows = list(filtered_rows)

            for col, direction in reversed(order_by):
                col = col.split(".")[-1]
                col_idx = column_index[col]

                filtered_rows.sort(
                    key=lambda row: (row[col_idx] is None, row[col_idx]),
                    reverse=(direction == "DESC")
                )

        if selected_columns == ["*"]:
            projected = list(filtered_rows)
        else:
            projected = [
                [row[column_index[col.split(".")[-1]]] for col in selected_columns]
                for row in filtered_rows
            ]

        if distinct:
            result = []
            for row in projected:
                if row not in result:
                    result.append(row)
            projected = result

        return projected if limit is None else projected[:limit]

    def select_aggregate(self, selected_columns: list, conditions: list,
                        group_by: list, having: list = None):
        """
        Execute GROUP BY with aggregate functions COUNT, SUM, AVG, MIN, MAX.

        selected_columns may contain expressions like COUNT(*), SUM(salary).
        Rows are first filtered by conditions, then grouped by group_by columns,
        then each group is reduced to one output row by applying aggregates.
        HAVING filters the grouped result using the same condition dicts as WHERE.
        """
        column_index = self._build_column_index()

        filtered = [
            row for row in self.rows
            if self._matches_conditions(row, conditions, column_index)
        ]

        # Build groups: key is tuple of group_by values
        groups = {}
        for row in filtered:
            key = tuple(row[column_index[col]] for col in group_by)
            if key not in groups:
                groups[key] = []
            groups[key].append(row)

        if not group_by and not groups:
            groups[()] = []  # COUNT over no rows is still one row

        result = []
        for key, group_rows in groups.items():
            output_row = []
            for col_expr in selected_columns:
                upper = col_expr.upper().strip()

                if upper == "COUNT(*)" or upper == "COUNT( * )":
                    output_row.append(len(group_rows))

                elif upper.startswith("COUNT(DISTINCT "):
                    inner = col_expr[15:].rstrip(")").strip().lower()
                    idx   = column_index[inner]
                    vals  = [r[idx] for r in group_rows if r[idx] is not None]
                    output_row.append(len(set(vals)))

                elif upper.startswith("COUNT("):
                    inner = col_expr[6:].rstrip(")").strip().lower()
                    idx   = column_index[inner]
                    output_row.append(sum(1 for r in group_rows if r[idx] is not None))

                elif upper.startswith("SUM("):
                    inner = col_expr[4:].rstrip(")").strip().lower()
                    idx   = column_index[inner]
                    vals  = [r[idx] for r in group_rows if r[idx] is not None]
                    output_row.append(sum(vals) if vals else None)

                elif upper.startswith("AVG("):
                    inner  = col_expr[4:].rstrip(")").strip().lower()
                    idx    = column_index[inner]
                    vals   = [r[idx] for r in group_rows if r[idx] is not None]
                    output_row.append(sum(vals) / len(vals) if vals else None)

                elif upper.startswith("MIN("):
                    inner = col_expr[4:].rstrip(")").strip().lower()
                    idx   = column_index[inner]
                    vals  = [r[idx] for r in group_rows if r[idx] is not None]
                    output_row.append(min(vals) if vals else None)

                elif upper.startswith("MAX("):
                    inner = col_expr[4:].rstrip(")").strip().lower()
                    idx   = column_index[inner]
                    vals  = [r[idx] for r in group_rows if r[idx] is not None]
                    output_row.append(max(vals) if vals else None)

                else:
                    col_name = col_expr.strip().lower()
                    if col_name not in column_index:
                        raise ValueError(f"Column '{col_name}' does not exist.")
                    output_row.append(group_rows[0][column_index[col_name]])

            result.append(output_row)

        # HAVING filters on the grouped output rows
        # Build a temporary column index for the output shape
        if having:
            having_index = {col.strip().lower(): i for i, col in enumerate(selected_columns)}
            result = [
                row for row in result
                if self._matches_conditions(row, having, having_index)
            ]

        return result







    def delete(self, conditions: list, db=None, checked: bool = False):
            """
            Delete all rows matching ALL conditions.
            Requires at least one WHERE condition.
            Writes a tombstone byte in place for each matching row using
            the stored byte offset for that row.
            Rebuilds all active indexes after deletion.
            Triggers ON DELETE CASCADE on child tables if db is provided.

            Returns the number of rows deleted.
            """
            if not conditions:
                raise ValueError(
                    "DELETE requires at least one WHERE condition. "
                    "Full table deletes are not supported yet."
                )

            column_index = self._build_column_index()

            for condition in conditions:
                if condition.get("type") == "simple":
                    cond_col = condition["column"].split(".")[-1]
                    if cond_col not in column_index:
                        raise ValueError(
                            f"Column '{condition['column']}' does not exist."
                        )

            # A cascade was already checked as a whole by the delete that began it
            if db is not None and not checked:
                matching = [row for row in self.rows
                            if self._matches_conditions(row, conditions, column_index)]
                self._check_delete_allowed(matching, db)

            surviving_rows    = []
            surviving_offsets = []
            deleted_rows      = []

            for row, slot  in zip(self.rows, self.row_offsets):
                if self._matches_conditions(row, conditions, column_index):
                    self.pager.delete_row_at(slot[0], slot[1])
                    deleted_rows.append(row)
                else:
                    surviving_rows.append(row)
                    surviving_offsets.append(slot)

            deleted_count = len(deleted_rows)

            if deleted_count > 0:
                self.rows        = surviving_rows
                self.row_offsets = surviving_offsets

                for col in self.index_manager.indexes:
                    if isinstance(col, str):
                        self.index_manager.rebuild(col, self.rows, column_index[col])

                for cols in self.composite_indexes:
                    key      = tuple(cols)
                    col_idxs = [column_index[c] for c in cols]
                    self.index_manager.rebuild_composite(key, self.rows, col_idxs)

                for col in self.hash_indexes:
                    self.index_manager.rebuild_hash(col, self.rows, column_index[col])

                self._apply_cascade_delete(deleted_rows, db)

            return deleted_count


    def compact(self):
        # rewrite file without tombstoned rows, then resync memory and indexes
        self.pager.compact()
        self.rows, self.row_offsets  = self.pager.load_all_rows()

        column_index = self._build_column_index()

        for col in self.index_manager.indexes:
            if isinstance(col, str):
                self.index_manager.rebuild(col, self.rows, column_index[col])

        for cols in self.composite_indexes:
            key      = tuple(cols)
            col_idxs = [column_index[c] for c in cols]
            self.index_manager.rebuild_composite(key, self.rows, col_idxs)

        for col in self.hash_indexes:
            self.index_manager.rebuild_hash(col, self.rows, column_index[col])











    def update(self, assignments: list, conditions: list, db=None):
        """
        Update specific columns in rows matching ALL conditions.
        Requires at least one WHERE condition.

        assignments: list of (column, value) tuples. If a value is a dict
        with type "arithmetic", it is resolved per row against that row's
        current value (e.g. salary = salary + 5000).
        conditions:  list of condition dicts for Expression.evaluate
        db:          optional database reference for FK and CASCADE

        Enforces types, NOT NULL, UNIQUE, composite UNIQUE, CHECK, FK constraints.
        Applies DEFAULT values if assignment value is None and default exists.
        Triggers ON UPDATE CASCADE on child tables if db is provided.
        Rewrites the .db file after updates via pager.
        Rebuilds all active B-Tree indexes after rewrite.

        Returns the number of rows updated.
        """
        if not conditions:
            raise ValueError(
                "UPDATE requires at least one WHERE condition. "
                "Full table updates are not supported yet."
            )

        column_index = self._build_column_index()
        column_types = {name: ctype for name, ctype in self.columns}
        numeric_types_for_arithmetic = ("int", "bigint", "float", "decimal", "money", "smallint", "tinyint")

        for col, value in assignments:
            if col not in column_index:
                raise ValueError(f"Column '{col}' does not exist.")

            if isinstance(value, dict) and value.get("type") == "arithmetic":
                column_type = column_types[col]
                base_type = column_type.split("(")[0]
                if base_type not in numeric_types_for_arithmetic:
                    raise ValueError(
                        f"Arithmetic SET is only supported on numeric columns, "
                        f"got '{column_type}' for column '{col}'."
                    )
                continue

            if isinstance(value, dict) and value.get("type") == "expr":
                continue  # checked per row, once it has a value

            if value is None and col in self.default_values:
                value = self.default_values[col]

            column_type = column_types[col]
            base_type = column_type.split("(")[0]
            expected_python_type = self.SUPPORTED_TYPES.get(base_type)
            if expected_python_type and value is not None and not isinstance(value, expected_python_type):
                raise TypeError(
                    f"Column '{col}' expects type '{column_type}', "
                    f"but got '{type(value).__name__}'."
                )
            if value is not None and base_type == "json":
                try:
                    json.loads(value)
                except (json.JSONDecodeError, TypeError):
                    raise ValueError(
                        f"Column '{col}' expects valid JSON, got {value!r}."
                    )

            if value is not None and col in self.custom_type_columns and db is not None:
                db.validate_composite_value(
                    self.custom_type_columns[col], json.loads(value)
                )

            if value is not None and base_type == "xml":
                try:
                    ET.fromstring(value)
                except ET.ParseError:
                    raise ValueError(
                        f"Column '{col}' expects valid XML, got {value!r}."
                    )

            if value is not None and base_type == "smallint" and not (-32768 <= value <= 32767):
                raise ValueError(f"Value {value} out of range for smallint.")
            if value is not None and base_type == "tinyint" and not (-128 <= value <= 127):
                raise ValueError(f"Value {value} out of range for tinyint.")

            if value is not None and base_type == "enum":
                allowed = self._enum_values(column_type)
                if value not in allowed:
                    raise ValueError(
                        f"Column '{col}' expects one of {allowed}, got {value!r}."
                    )

            if value is not None and base_type in ("uuid", "uniqueidentifier"):
                try:
                    uuid.UUID(value)
                except (ValueError, AttributeError, TypeError):
                    raise ValueError(
                        f"Column '{col}' expects a valid UUID, got {value!r}."
                    )

            if col == self.primary_key and value is None:
                raise ValueError(
                    f"PRIMARY KEY column '{self.primary_key}' cannot be set to NULL."
                )

            if col in self.not_null_columns and value is None:
                raise ValueError(f"Column '{col}' cannot be set to NULL.")

        for condition in conditions:
            if condition.get("type") == "simple":
                if condition["column"] not in column_index:
                    raise ValueError(
                        f"Column '{condition['column']}' does not exist."
                    )

        updated_count = 0
        updated_rows  = []
        old_rows      = []
        new_rows      = []

        for row in self.rows:
            if self._matches_conditions(row, conditions, column_index):
                new_row = list(row)

                for col, value in assignments:
                    if isinstance(value, dict) and value.get("type") == "arithmetic":
                        current = row[column_index[col]]
                        if current is None:
                            raise ValueError(
                                f"Cannot apply arithmetic update to NULL value in column '{col}'."
                            )
                        op        = value["op"]
                        operand   = value["operand"]
                        col_type  = column_types[col]
                        base_type = col_type.split("(")[0]

                        if base_type in ("decimal", "money") and not isinstance(operand, Decimal):
                            operand = Decimal(str(operand))

                        if op == "+": value = current + operand
                        elif op == "-": value = current - operand
                        elif op == "*": value = current * operand
                        elif op == "/": value = current / operand
                        elif op == "%": value = current % operand

                        if base_type == "smallint" and not (-32768 <= value <= 32767):
                            raise ValueError(f"Value {value} out of range for smallint.")
                        if base_type == "tinyint" and not (-128 <= value <= 127):
                            raise ValueError(f"Value {value} out of range for tinyint.")

                    elif isinstance(value, dict) and value.get("type") == "expr":
                        # read from the old row, as SQL does
                        value = convert(
                            expressions.value(value["node"], row, column_index),
                            column_types[col])

                    elif value is None and col in self.default_values:
                        value = self.default_values[col]

                    if col in self.unique_columns:
                        idx = column_index[col]
                        for existing_row in self.rows:
                            if existing_row[idx] == value and existing_row != row:
                                raise ValueError(
                                    f"Duplicate value for UNIQUE column '{col}'."
                                )

                    new_row[column_index[col]] = value

                for col_name, col_type in self.columns:
                    idx = column_index[col_name]
                    if idx < len(new_row) and new_row[idx] is not None:
                        base = col_type.split("(")[0]
                        if base == "decimal" and not isinstance(new_row[idx], Decimal):

                            scale = int(col_type[col_type.index(",")+1:col_type.index(")")])
                            quantizer = Decimal(10) ** -scale
                            new_row[idx] = Decimal(str(new_row[idx])).quantize(quantizer)
                        elif base == "money" and not isinstance(new_row[idx], Decimal):
                            new_row[idx] = Decimal(str(new_row[idx])).quantize(Decimal("0.01"))

                self._validate_composite_unique(new_row, exclude_row=row)
                self._validate_check_constraints(new_row)
                self._validate_foreign_keys(new_row, db)

                old_rows.append(row)
                new_rows.append(new_row)
                updated_rows.append(new_row)
                updated_count += 1
            else:
                updated_rows.append(row)

        if updated_count > 0 and db is not None:
            for column in {fk["ref_column"] for _, fk in self._referencing_keys(db)}:
                idx = column_index[column]
                gone = ({row[idx] for row in old_rows} - {None}
                        - {row[idx] for row in updated_rows})
                if gone:
                    self._check_key_change_allowed(column, gone, db)

        if updated_count > 0:
            self.pager.rewrite_all_rows(updated_rows)
            _, self.row_offsets = self.pager.load_all_rows()

            self.rows = updated_rows
            if self.auto_increment is not None:
                idx = column_index[self.auto_increment["column"]]
                self._advance_auto_increment(max(row[idx] for row in new_rows))

            for col in self.index_manager.indexes:
                if isinstance(col, str):
                    self.index_manager.rebuild(col, self.rows, column_index[col])

            for cols in self.composite_indexes:
                key      = tuple(cols)
                col_idxs = [column_index[c] for c in cols]
                self.index_manager.rebuild_composite(key, self.rows, col_idxs)

            for col in self.hash_indexes:
                self.index_manager.rebuild_hash(col, self.rows, column_index[col])

            # Trigger CASCADE updates in child tables
            self._apply_cascade_update(old_rows, new_rows, db)

        return updated_count