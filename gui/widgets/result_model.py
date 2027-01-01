from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt


class ResultModel(QAbstractTableModel):
    """Serves result cells on demand, so only visible ones are ever built."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._columns, self._rows = [], []

    def set_result(self, columns, rows):
        self.beginResetModel()
        self._columns, self._rows = list(columns), rows if columns else []
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._columns)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role == Qt.ItemDataRole.DisplayRole:
            return str(self._rows[index.row()][index.column()])
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return str(self._columns[section])
        return str(section + 1)
