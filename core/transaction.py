import copy
import os
import shutil
import tempfile

from storage import journal
class Transaction:
    """
    Represents an active transaction with full SAVEPOINT support.

    Operations are buffered and applied atomically on COMMIT.
    SAVEPOINTs allow partial rollback within a transaction without
    discarding the entire operation buffer.

    Each operation is stored as a dict:
    {
        "type": "insert" | "delete" | "update",
        "table": table_name,
        "args": operation-specific arguments
    }
    """

    def __init__(self):
        self.operations  = []
        self.savepoints  = {}  # name -> index into operations list at save time
        self.active      = True
        self.seen        = {}  # table name -> fingerprint at first write

    def add(self, op_type: str, table_name: str, **kwargs):
        """
        Buffer an operation for later execution.
        op_type: insert, delete, or update
        """
        self.operations.append({
            "type":  op_type,
            "table": table_name,
            "args":  kwargs
        })

    def savepoint(self, name: str):
        """
        Create a named savepoint at the current position in the operation buffer.
        Rolling back to this savepoint discards all operations added after it.
        Raises if a savepoint with this name already exists.
        """
        if name in self.savepoints:
            raise ValueError(
                f"Savepoint '{name}' already exists. "
                "Release it before creating a new one with the same name."
            )
        self.savepoints[name] = len(self.operations)

    def rollback_to_savepoint(self, name: str):
        """
        Discard all operations buffered after the named savepoint.
        The savepoint itself is kept so it can be rolled back to again.
        Raises if the savepoint does not exist.
        """
        if name not in self.savepoints:
            raise ValueError(f"Savepoint '{name}' does not exist.")

        idx = self.savepoints[name]
        self.operations = self.operations[:idx]

    def release_savepoint(self, name: str):
        """
        Remove a named savepoint without rolling back.
        Operations buffered after the savepoint are kept.
        Raises if the savepoint does not exist.
        """
        if name not in self.savepoints:
            raise ValueError(f"Savepoint '{name}' does not exist.")
        del self.savepoints[name]

    # ── private workspace ────────────────────────────────────────
    # Pending changes are applied to a throwaway copy of the database, so
    # the transaction can read them while nobody else can.

    _copy = None        # (folder, database, committed_state, applied_ops)

    @staticmethod
    def fingerprint(table) -> int:
        return hash(repr((table.columns, table.rows)))

    def add_seen(self, db, table_name: str):
        """Remember what a table looked like when we first changed it."""
        if table_name in db.tables:
            self.seen.setdefault(table_name,
                                 self.fingerprint(db.tables[table_name]))

    def workspace(self, db):
        """A copy of the database with this transaction's changes applied."""
        state = {n: self.fingerprint(t) for n, t in db.tables.items()}
        if self._copy:
            _, work, old_state, applied = self._copy
            if old_state != state or applied != self.operations[:len(applied)]:
                self.close()  # someone committed, or we rolled back
        if not self._copy:
            folder = tempfile.TemporaryDirectory()
            for name in os.listdir(db.folder):
                if name.endswith((".db", ".schema")) or name in (
                        "views.json", "custom_types.json", "procedures.json"):
                    shutil.copy(os.path.join(db.folder, name), folder.name)
            self._copy = (folder, type(db)(folder.name), state, [])

        folder, work, state, applied = self._copy
        try:
            for op in self.operations[len(applied):]:
                self._apply(work, op)
                applied.append(op)
        except Exception:
            self.close()
            raise
        return work

    def close(self):
        if self._copy:
            self._copy[0].cleanup()
            self._copy = None

    @staticmethod
    def _apply(db, op) -> str:
        name, args = op["table"], copy.deepcopy(op["args"])
        table = db.get_table(name)
        if op["type"] == "insert":
            table.insert(args["row"], db=db)
            return f"Row inserted into '{name}'."
        if op["type"] == "delete":
            count = table.delete(args["conditions"], db=db)
            return f"{count} row(s) deleted from '{name}'."
        count = table.update(args["assignments"], args["conditions"], db=db)
        return f"{count} row(s) updated in '{name}'."

    def commit(self, db) -> list:
        """
        Apply all changes or none. They are tried on the private copy first.
        If another session changed a table we wrote to, the first to commit
        wins and this transaction is cancelled.
        """
        try:
            for name, seen in self.seen.items():
                if (name not in db.tables
                        or self.fingerprint(db.tables[name]) != seen):
                    raise ValueError(
                        f"Conflict: '{name}' was changed by another session. "
                        "Transaction cancelled, please retry.")
            self.close()
            self.workspace(db)  # raises on the first change that cannot apply
            journal.start(db)
            try:
                results = [self._apply(db, op) for op in self.operations]
            except BaseException:
                journal.recover(db.folder)
                fresh = type(db)(db.folder)  # reload, keeping the shared dict
                db.tables.clear()
                db.tables.update(fresh.tables)
                raise
            journal.finish(db.folder)
            return results
        finally:
            self.close()
            self.operations.clear()
            self.savepoints.clear()
            self.active = False

    def rollback(self):
        """
        Discard all buffered operations and all savepoints.
        Nothing was written to disk so nothing needs to be undone.
        """
        self.close()
        self.operations.clear()
        self.savepoints.clear()
        self.active = False