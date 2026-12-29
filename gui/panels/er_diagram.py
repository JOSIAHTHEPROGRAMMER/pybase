from PyQt6.QtWidgets import QWidget, QVBoxLayout, QLabel, QScrollArea, QFrame
from PyQt6.QtCore import Qt

from gui.widgets.text import wrap_type

BACKGROUND   = "#0f0f0f"
PANEL        = "#1a1a1a"
BORDER       = "#2e2e2e"
ACCENT       = "#00e599"
TEXT_PRIMARY = "#ededed"
TEXT_MUTED   = "#a0a0a0"
FK_COLOR     = "#60a5fa"

# Layout sizes. One data unit is one inch, so text never shrinks or grows
# relative to the boxes around it.
DPI      = 100
HEADER_H = 0.40
LINE_H   = 0.18
ROW_PAD  = 0.10
PAD      = 0.14
MARKER   = 0.34   # room a relationship symbol needs beside a box
LANE     = 0.12   # spacing between parallel relationship lines

try:
    import matplotlib
    matplotlib.use("QtAgg")
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.figure import Figure
    from matplotlib.patches import FancyBboxPatch
    from matplotlib.textpath import TextPath
    from matplotlib.font_manager import FontProperties
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False


class ERDiagramPanel(QWidget):
    """
    Entity Relationship diagram panel.

    Renders a live diagram of all tables and their columns.
    Draws a line for every foreign key declared with REFERENCES.
    Boxes are sized from their text, and lines run only through the gaps
    between boxes, so nothing is drawn over a name or a type.
    Draws crow foot notation on relationship lines.
    Refreshes automatically after every DDL operation.
    """

    def __init__(self, db):
        super().__init__()
        self.db = db
        self._build_ui()

    def _build_ui(self):
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(8, 8, 8, 8)

        if not MATPLOTLIB_AVAILABLE:
            msg = QLabel(
                "Install matplotlib to enable ER diagrams:\n"
                "pip install matplotlib"
            )
            msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
            msg.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
            self.layout_.addWidget(msg)
            return

        self.figure = Figure(facecolor=BACKGROUND, dpi=DPI)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setStyleSheet(f"background-color: {BACKGROUND};")
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setStyleSheet(f"QScrollArea {{ background-color: {BACKGROUND}; }}")
        self.scroll.setWidget(self.canvas)
        self.layout_.addWidget(self.scroll)

        self.placeholder = QLabel(
            "No tables yet.\n\nCreate a table to see the ER diagram."
        )
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.layout_.addWidget(self.placeholder)

        self.refresh()

    def _detect_relationships(self):
        """
        Read foreign key relationships directly from table schema.
        No naming convention guessing - only real FK constraints
        registered via REFERENCES are shown.

        Returns a list of tuples:
            (from_table, from_col, to_table, to_col)
        where from_table is the many side and to_table is the one side.
        """
        relationships = []

        for table_name, table in self.db.tables.items():
            for fk in table.foreign_keys:
                relationships.append((
                    table_name,
                    fk["column"],
                    fk["ref_table"],
                    fk["ref_column"]
                ))

        return relationships

    def _draw_bar(self, ax, x, y):
        ax.plot([x, x], [y - 0.09, y + 0.09],
                color=FK_COLOR, linewidth=1.8, zorder=7, solid_capstyle="round")

    def _draw_crow_foot(self, ax, x, y, side):
        """
        Many side: three toes touching the box, plus a bar for mandatory.
        side is +1 when the line leaves the right of the box, -1 for the left.
        """
        tip = x + side * 0.18
        for toe in (y - 0.09, y, y + 0.09):
            ax.plot([tip, x], [y, toe], color=FK_COLOR, linewidth=1.4, zorder=7)
        self._draw_bar(ax, x + side * 0.24, y)

    def _draw_one_marker(self, ax, x, y, side):
        """One side: a double bar next to the box."""
        self._draw_bar(ax, x + side * 0.08, y)
        self._draw_bar(ax, x + side * 0.15, y)

    @staticmethod
    def _text_width(text, size, **font):
        """Width in inches that text will take when drawn."""
        if not text.strip():
            return 0.0
        path = TextPath((0, 0), text.replace("$", "S"), size=size,
                        prop=FontProperties(**font))
        return path.get_extents().width / 72

    def _measure_table(self, table_name, table, fk_columns):
        """Work out the rows of one box and how wide its columns must be."""
        rows = []
        for col_name, col_type in table.columns:
            is_pk = col_name == table.primary_key
            is_fk = (table_name, col_name) in fk_columns

            tags = []
            if col_name in table.unique_columns and not is_pk:
                tags.append("UQ")
            if table.index_manager.has_index(col_name):
                tags.append("IDX")
            badge = f"  [{', '.join(tags)}]" if tags else ""

            lines = wrap_type(col_type, 26)
            rows.append({
                "column": col_name,
                "prefix": "PK" if is_pk else "FK" if is_fk else "",
                "name":   f"{col_name}{badge}",
                "type":   "\n".join(lines),
                "height": len(lines) * LINE_H + ROW_PAD,
                "color":  ACCENT if is_pk else FK_COLOR if is_fk else TEXT_PRIMARY,
            })

        name_w = max((self._text_width(r["name"], 8.5) for r in rows), default=0)
        type_w = max((self._text_width(line, 8, style="italic")
                      for r in rows for line in r["type"].split("\n")), default=0)
        body_w = PAD + 0.30 + name_w + 0.30 + type_w + PAD
        head_w = self._text_width(table_name, 10, weight="bold") + 2 * PAD

        return {
            "rows":   rows,
            "width":  max(body_w, head_w, 2.0),
            "height": HEADER_H + sum(r["height"] for r in rows) + 2 * ROW_PAD,
        }

    def _row_centre(self, box, column):
        """y position of the middle of a column's row."""
        y = box["y"] - HEADER_H - ROW_PAD
        for row in box["rows"]:
            if row["column"] == column:
                return y - row["height"] / 2
            y -= row["height"]
        return box["y"] - HEADER_H / 2

    def refresh(self):
        """
        Redraw the full ER diagram from the current database state.
        Called after every DDL operation via ResultsPanel.refresh_er.
        Clears the figure completely before redrawing.
        """
        if not MATPLOTLIB_AVAILABLE:
            return

        self.figure.clear()

        if not self.db.tables:
            self.scroll.hide()
            self.placeholder.show()
            return

        self.placeholder.hide()
        self.scroll.show()

        relationships = [r for r in self._detect_relationships()
                         if r[2] in self.db.tables]
        fk_columns = {(r[0], r[1]) for r in relationships}

        sorted_tables = sorted(self.db.tables.items())
        ncols = min(3, len(sorted_tables))
        nrows = (len(sorted_tables) + ncols - 1) // ncols

        boxes = {}
        for i, (name, table) in enumerate(sorted_tables):
            box = self._measure_table(name, table, fk_columns)
            box["col"], box["row"] = i % ncols, i // ncols
            boxes[name] = box

        # Every box in a column shares the widest width
        col_w = [max(b["width"] for b in boxes.values() if b["col"] == c)
                 for c in range(ncols)]
        row_h = [max(b["height"] for b in boxes.values() if b["row"] == r)
                 for r in range(nrows)]

        # Plan each line: which gap beside each box it uses (gutter g is left of
        # column g) and, if the two differ, the gap between rows it crosses in
        gutter_lanes = [0] * (ncols + 1)
        channel_lanes = [0] * nrows
        routes = []
        for from_table, from_col, to_table, to_col in relationships:
            a, b = boxes[from_table], boxes[to_table]
            if b["col"] > a["col"]:
                side_a, side_b = 1, -1
            elif b["col"] < a["col"]:
                side_a, side_b = -1, 1
            else:
                side_a, side_b = 1, 1
            g_a = a["col"] + (side_a > 0)
            g_b = b["col"] + (side_b > 0)

            lane_a = gutter_lanes[g_a]
            gutter_lanes[g_a] += 1
            lane_b = channel = None
            if g_a != g_b:
                lane_b = gutter_lanes[g_b]
                gutter_lanes[g_b] += 1
                channel = (b["row"], channel_lanes[b["row"]])
                channel_lanes[b["row"]] += 1
            routes.append((a, b, from_col, to_col, side_a, side_b,
                           g_a, lane_a, g_b, lane_b, channel))

        gutter_w = [2 * MARKER + max(n, 1) * LANE for n in gutter_lanes]
        channel_h = [0.40 + n * LANE for n in channel_lanes]

        # Positions, measured from the top left corner
        col_x, x = [], 0.0
        for c in range(ncols):
            x += gutter_w[c]
            col_x.append(x)
            x += col_w[c]
        total_w = x + gutter_w[ncols]

        row_top, channel_top, y = [], [], 0.0
        for r in range(nrows):
            channel_top.append(y)
            y -= channel_h[r]
            row_top.append(y)
            y -= row_h[r]
        total_h = -y + 0.30

        for box in boxes.values():
            box["x"], box["y"] = col_x[box["col"]], row_top[box["row"]]
            box["width"] = col_w[box["col"]]

        def lane_x(gutter, lane):
            left = col_x[gutter - 1] + col_w[gutter - 1] if gutter else 0.0
            return left + MARKER + (lane + 0.5) * LANE

        # The canvas is exactly as big as the diagram; the scroll area handles the rest
        self.figure.set_size_inches(total_w, total_h, forward=False)
        self.canvas.setFixedSize(int(total_w * DPI), int(total_h * DPI))

        ax = self.figure.add_axes((0, 0, 1, 1))
        ax.set_xlim(0, total_w)
        ax.set_ylim(-total_h, 0)
        ax.axis("off")
        self.figure.patch.set_facecolor(BACKGROUND)

        for table_name, box in boxes.items():
            x, y, w, h = box["x"], box["y"], box["width"], box["height"]

            ax.add_patch(FancyBboxPatch(
                (x, y - h), w, h, boxstyle="round,pad=0.02",
                facecolor=PANEL, edgecolor=BORDER, linewidth=1.5, zorder=2
            ))
            ax.add_patch(FancyBboxPatch(
                (x, y - HEADER_H), w, HEADER_H, boxstyle="round,pad=0.02",
                facecolor="#0d1f1a", edgecolor=ACCENT, linewidth=1.8, zorder=3
            ))
            ax.text(
                x + w / 2, y - HEADER_H / 2, table_name,
                ha="center", va="center", fontsize=10, fontweight="bold",
                color=ACCENT, zorder=4, parse_math=False
            )

            top = y - HEADER_H - ROW_PAD
            for j, row in enumerate(box["rows"]):
                cy = top - row["height"] / 2
                ax.text(x + PAD, cy, row["prefix"], ha="left", va="center",
                        fontsize=8.5, color=row["color"], zorder=4)
                ax.text(x + PAD + 0.30, cy, row["name"], ha="left", va="center",
                        fontsize=8.5, color=row["color"], zorder=4, parse_math=False)
                ax.text(x + w - PAD, cy, row["type"], ha="right", va="center",
                        fontsize=8, color=TEXT_MUTED, style="italic",
                        zorder=4, parse_math=False)
                top -= row["height"]
                if j < len(box["rows"]) - 1:
                    ax.plot([x + 0.08, x + w - 0.08], [top, top],
                            color=BORDER, linewidth=0.5, zorder=3)

        for (a, b, from_col, to_col, side_a, side_b,
             g_a, lane_a, g_b, lane_b, channel) in routes:
            x_from = a["x"] + (a["width"] if side_a > 0 else 0)
            x_to = b["x"] + (b["width"] if side_b > 0 else 0)
            y_from = self._row_centre(a, from_col)
            y_to = self._row_centre(b, to_col)

            first = lane_x(g_a, lane_a)
            points = [(x_from, y_from), (first, y_from)]
            if channel:
                row, lane = channel
                across = channel_top[row] - 0.20 - (lane + 0.5) * LANE
                second = lane_x(g_b, lane_b)
                points += [(first, across), (second, across), (second, y_to)]
            else:
                points.append((first, y_to))
            points.append((x_to, y_to))

            ax.plot(*zip(*points), color=FK_COLOR, linewidth=1.4,
                    linestyle="dashed", zorder=5, alpha=0.85)
            self._draw_crow_foot(ax, x_from, y_from, side_a)
            self._draw_one_marker(ax, x_to, y_to, side_b)

        self.canvas.draw()
