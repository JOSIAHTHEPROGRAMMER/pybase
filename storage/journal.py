"""Makes COMMIT all or nothing, even if the program dies part way through."""
import json
import os
import shutil

FOLDER = ".commit_journal"
READY = "ready.json"


def start(db):
    """Save every table file before a commit changes any of them."""
    journal = os.path.join(db.folder, FOLDER)
    shutil.rmtree(journal, ignore_errors=True)
    os.makedirs(journal)
    names = [f"{t}{ext}" for t in db.tables for ext in (".db", ".schema")]
    for name in names:
        with open(os.path.join(db.folder, name), "rb") as source, \
                open(os.path.join(journal, name), "wb") as copy:
            copy.write(source.read())
            copy.flush()
            os.fsync(copy.fileno())
    # Written last: without it, the commit never started changing anything
    temp = os.path.join(journal, READY + ".tmp")
    with open(temp, "w") as f:
        json.dump(names, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, os.path.join(journal, READY))


def finish(folder):
    """The commit is complete. Removing the marker is the point of no return."""
    journal = os.path.join(folder, FOLDER)
    os.remove(os.path.join(journal, READY))
    shutil.rmtree(journal, ignore_errors=True)


def recover(folder):
    """Undo an unfinished commit. Safe to run repeatedly."""
    journal = os.path.join(folder, FOLDER)
    marker = os.path.join(journal, READY)
    if os.path.exists(marker):
        with open(marker) as f:
            names = json.load(f)
        for name in names:
            shutil.copy(os.path.join(journal, name), os.path.join(folder, name))
            stem = os.path.splitext(name)[0]
            for extra in (".wal", ".idx"):  # these describe the undone state
                if os.path.exists(os.path.join(folder, stem + extra)):
                    os.remove(os.path.join(folder, stem + extra))
    shutil.rmtree(journal, ignore_errors=True)