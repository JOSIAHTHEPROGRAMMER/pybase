"""Run an import on a background thread behind a modal progress dialog."""
from PyQt6.QtCore import QEventLoop, Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QProgressDialog

from query.importer import import_tables


class ImportWorker(QThread):
    progress = pyqtSignal(int, int)

    def __init__(self, db, plans):
        super().__init__()
        self.db, self.plans = db, plans
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = import_tables(self.db, self.plans, self.progress.emit)
        except Exception as exc:
            self.error = exc


class _Progress(QProgressDialog):
    def reject(self):
        pass  # Esc or the close button must not unlock the app mid-import


def run_import(parent, db, plans):
    """Return import_tables' result, keeping the window responsive."""
    dialog = _Progress("Importing…", None, 0, 0, parent)
    dialog.setWindowTitle("Import")
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.setMinimumDuration(0)
    dialog.setAutoReset(False)
    dialog.setAutoClose(False)

    def update(done, total):
        dialog.setMaximum(total)
        dialog.setValue(done)

    worker, loop = ImportWorker(db, plans), QEventLoop()
    worker.progress.connect(update)
    worker.finished.connect(loop.quit)
    dialog.show()
    worker.start()
    loop.exec()
    worker.wait()
    dialog.hide()
    dialog.deleteLater()

    if worker.error:
        raise worker.error
    return worker.result