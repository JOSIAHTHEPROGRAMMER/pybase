"""Back up the whole database to one zip, and restore it."""
import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile

from core.database import Database

VERSION = 1
SHARED = ("views.json", "custom_types.json", "procedures.json")


def _is_backup_file(name):
    return name in SHARED or re.fullmatch(r"\w+\.(db|schema)", name) is not None


def _require_no_transaction(db):
    if db.in_transaction():
        raise ValueError("COMMIT or ROLLBACK first.")


def backup(db, path):
    """Write a backup zip. Returns (table_count, final_path)."""
    _require_no_transaction(db)
    if not path.lower().endswith(".zip"):
        path += ".zip"
    names = [f"{t}{ext}" for t in db.tables for ext in (".db", ".schema")]
    names += [n for n in SHARED
              if os.path.exists(os.path.join(db.folder, n))]
    temp = path + ".tmp"
    try:
        sums = {}
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in names:
                with open(os.path.join(db.folder, name), "rb") as f:
                    data = f.read()
                sums[name] = hashlib.sha256(data).hexdigest()
                archive.writestr(name, data)
            archive.writestr("manifest.json", json.dumps(
                {"version": VERSION, "files": sums}))
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    return len(db.tables), path


def restore(db, path):
    """
    Replace the database with a backup. Everything is checked in a temporary
    folder first, so a bad backup leaves the current data untouched.
    """
    _require_no_transaction(db)
    folder = os.path.abspath(db.folder)
    staging = tempfile.mkdtemp(dir=os.path.dirname(folder), prefix="restore_")
    old = staging + "_old"
    try:
        with zipfile.ZipFile(path) as archive:
            try:
                manifest = json.loads(archive.read("manifest.json"))
            except KeyError:
                raise ValueError("This is not a PyBase backup.")
            if manifest.get("version") != VERSION:
                raise ValueError("Unsupported backup version.")
            for name, expected in manifest["files"].items():
                if not _is_backup_file(name):  # blocks paths like ../x
                    raise ValueError(f"Unexpected file in backup: {name}")
                data = archive.read(name)
                if hashlib.sha256(data).hexdigest() != expected:
                    raise ValueError(f"Backup is damaged: {name}")
                with open(os.path.join(staging, name), "wb") as f:
                    f.write(data)

        Database(staging)  # raises if the files cannot be loaded

        # Keep unrelated files such as query history
        for name in os.listdir(folder):
            source = os.path.join(folder, name)
            managed = name in SHARED or name.endswith(
                (".db", ".schema", ".wal", ".idx", ".tmp"))
            if os.path.isfile(source) and not managed:
                shutil.copy2(source, staging)

        os.rename(folder, old)
        try:
            os.rename(staging, folder)
        except OSError:
            os.rename(old, folder)
            raise
        shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    db.__init__(db.folder)  # reload in place: the GUI panels share this object
    return len(db.tables)