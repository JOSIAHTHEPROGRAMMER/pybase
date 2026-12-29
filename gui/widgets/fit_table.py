from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QTableWidget


class FitTable(QTableWidget):
    """
    Table whose columns are always wide enough for their contents.
    Spare width is shared between columns; otherwise the table scrolls.
    """

    def __init__(self, *args):
        super().__init__(*args)
        self.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)

    def fit_columns(self):
        count = self.columnCount()
        if not count:
            return
        self.resizeColumnsToContents()
        spare = self.viewport().width() - sum(self.columnWidth(i) for i in range(count))
        if spare > 0:
            for i in range(count):
                self.setColumnWidth(i, self.columnWidth(i) + spare // count)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_columns()
