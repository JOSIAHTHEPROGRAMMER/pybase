from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QTableView, QTableWidget


class _Fit:
    """
    Table whose columns are always wide enough for their contents.
    Spare width is shared between columns; otherwise the table scrolls.
    """

    def __init__(self, *args):
        super().__init__(*args)
        self.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.setHorizontalScrollMode(QTableView.ScrollMode.ScrollPerPixel)

    def fit_columns(self):
        model = self.model()
        count = model.columnCount() if model else 0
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


class FitTable(_Fit, QTableWidget):
    pass


class FitView(_Fit, QTableView):
    pass
