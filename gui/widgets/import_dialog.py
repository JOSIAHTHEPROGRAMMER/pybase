"""Preview a file's tables before importing: pick, rename and set types."""
import json

from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QMessageBox, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget
)

from gui.widgets.fit_table import FitTable
from query.importer import TYPES, key_problem

PREVIEW_ROWS = 200


def _shown(value):
    if value is None:
        return "NULL"
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


class ImportDialog(QDialog):
    def __init__(self, db, tables, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Import preview")
        self.resize(760, 420)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        self.pages = [self._add_page(tabs, t) for t in tables]

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._check_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_page(self, tabs, data):
        page = QWidget()
        box = QVBoxLayout(page)
        include = QCheckBox("Import this table")
        include.setChecked(True)
        target = QComboBox()
        target.setEditable(True)  # type a new name or pick a table to append to
        target.addItems(sorted(self.db.tables))
        target.setCurrentText(data["name"])

        # Row 0 holds the type pickers, then the editable data rows
        sample = data["rows"][:PREVIEW_ROWS]
        grid = FitTable(len(sample) + 1, len(data["columns"]))
        grid.setHorizontalHeaderLabels(data["columns"])
        grid.setVerticalHeaderLabels(
            ["type"] + [str(i + 1) for i in range(len(sample))])
        combos = []
        for c, suggested in enumerate(data["types"]):
            combo = QComboBox()
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            grid.setCellWidget(0, c, combo)
            combos.append(combo)
            for r, row in enumerate(sample, start=1):
                grid.setItem(r, c, QTableWidgetItem(_shown(row[c])))

        key = QComboBox()
        key.addItems(["None", *data["columns"]])
        if "id" in data["columns"] and not key_problem(data, "id"):
            key.setCurrentText("id")

        def refresh(name):
            existing = self.db.tables.get(name.strip().lower())
            known = dict(existing.columns) if existing else {}
            for column, suggested, combo in zip(
                    data["columns"], data["types"], combos):
                combo.clear()
                if existing:  # appending: the table decides the types
                    combo.addItem(known.get(column, "no such column"))
                else:
                    combo.addItems(TYPES)
                    combo.setCurrentText(suggested)
                combo.setEnabled(existing is None)
            key.setEnabled(existing is None)  # existing tables keep their keys
            grid.fit_columns()

        target.currentTextChanged.connect(refresh)
        refresh(target.currentText())
        row = QFormLayout()
        row.addRow("Table name", target)
        row.addRow("Primary key", key)
        box.addWidget(include)
        box.addLayout(row)
        box.addWidget(grid)
        tabs.addTab(page, data["name"])
        return data, include, target, combos, grid, key

    @staticmethod
    def _edited_rows(data, grid):
        """Copy the rows, applying only the cells the user changed."""
        rows = [list(row) for row in data["rows"]]
        for r, row in enumerate(rows[:PREVIEW_ROWS], start=1):
            for c, original in enumerate(row):
                text = grid.item(r, c).text()
                if text != _shown(original):
                    row[c] = None if text.strip() in ("", "NULL") else text
        return rows

    def _check_and_accept(self):
        """Keep the preview open, with edits intact, if a key is not valid."""
        try:
            for plan in self.plans():
                key = plan["primary_key"]
                problem = key and key_problem(plan, key)
                if problem:
                    raise ValueError(f"{plan['name']}: {problem}")
        except ValueError as exc:
            QMessageBox.warning(self, "Check your import", str(exc))
            return
        self.accept()

    def plans(self):
        chosen = []
        for data, include, target, combos, grid, key in self.pages:
            name = target.currentText().strip().lower()
            if include.isChecked() and name:
                chosen.append({**data, "name": name,
                               "rows": self._edited_rows(data, grid),
                               "types": [c.currentText() for c in combos],
                               "primary_key": key.currentText()
                               if key.isEnabled() and key.currentIndex() else None})
        if not chosen:
            raise ValueError("No tables selected.")
        return chosen