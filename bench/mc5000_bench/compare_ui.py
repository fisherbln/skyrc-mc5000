"""Two to four runs over each other, lined up at their start."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .chart import SERIES, Series, draw_grid, draw_time_axis, value_at
from .charger import format_elapsed
from .history import Run

MIN_RUNS, MAX_RUNS = 2, 4

# Letter, dash pattern and color all say which run a line is, so it never depends on
# color alone. The colors stay apart for color-blind readers on light and dark.
LETTERS = "ABCD"
DASHES: list[list[float]] = [[], [7, 3], [2, 2.5], [9, 3, 2, 3]]
LIGHT = ["#0072B2", "#D55E00", "#009E73", "#A0459B"]
DARK = ["#3D9BDC", "#E0702A", "#12A880", "#C46FBE"]


def line_pen(index: int, palette: QPalette) -> QPen:
    dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
    pen = QPen(QColor((DARK if dark else LIGHT)[index]), 2.4)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    if DASHES[index]:
        pen.setDashPattern(DASHES[index])
    return pen


@dataclass
class Line:
    index: int  # which letter, dash and color
    run: Run
    data: dict[str, list[tuple[float, float]]]  # seconds since the run's start

    @classmethod
    def of(cls, index: int, run: Run) -> "Line":
        # A reading taken just before the start counts as the start.
        return cls(index, run, {
            key: [(max(0.0, t - run.start), abs(v) if key == "current" else v) for t, v in points]
            for key, points in run.curve.items() if points})

    @property
    def length(self) -> float:
        last = max((points[-1][0] for points in self.data.values()), default=0.0)
        return max(last, self.run.end - self.run.start if self.run.end else 0.0)


class LineSample(QWidget):
    """The legend's piece of line with its letter."""

    def __init__(self, index: int) -> None:
        super().__init__()
        self.index = index
        self.setFixedSize(110, 32)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        font = QFont(self.font())
        font.setBold(True)
        p.setFont(font)
        p.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        p.drawText(QRectF(0, 0, 28, self.height()), Qt.AlignmentFlag.AlignVCenter,
                   LETTERS[self.index])
        p.setPen(line_pen(self.index, self.palette()))
        p.drawLine(QPointF(30, self.height() / 2), QPointF(100, self.height() / 2))
        p.end()


class CompareChart(QWidget):
    """One pane per measurement; every run drawn from time zero."""

    LEFT, RIGHT, TOP, GAP, BOTTOM = 92, 40, 38, 24, 34

    def __init__(self) -> None:
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(360)
        self.lines: list[Line] = []
        self.cursor: float | None = None
        self.empty_text = "Loading…"

    def set_lines(self, lines: list[Line]) -> None:
        self.lines = lines
        self.update()

    @property
    def span(self) -> float:
        return max([60.0, *(line.length for line in self.lines)])

    def panes(self) -> list[Series]:
        return [s for s in SERIES if any(s.key in line.data for line in self.lines)]

    def values_at(self, key: str, t: float) -> list[tuple[str, float | None]]:
        """Each run's value at this time; None before its first reading or after its end."""
        return [(LETTERS[line.index],
                 value_at(line.data[key], t) if t <= line.length else None)
                for line in self.lines if key in line.data]

    # ----- input (mouse events also come from touch) -----

    def _set_cursor(self, x: float) -> None:
        width = max(1.0, self.width() - self.LEFT - self.RIGHT)
        self.cursor = min(1.0, max(0.0, (x - self.LEFT) / width)) * self.span
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._set_cursor(event.position().x())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._set_cursor(event.position().x())

    def mouseDoubleClickEvent(self, _event) -> None:  # noqa: N802
        self.cursor = None
        self.update()

    # ----- drawing -----

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        text = palette.color(QPalette.ColorRole.WindowText)
        muted = palette.color(QPalette.ColorRole.PlaceholderText)
        grid = QColor(muted)
        grid.setAlpha(60)
        panes = self.panes()
        if not panes:
            p.setPen(muted)
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            p.end()
            return
        small, bold = QFont(self.font()), QFont(self.font())
        small.setPointSizeF(max(8.0, self.font().pointSizeF() * 0.72))
        bold.setPointSizeF(max(9.0, self.font().pointSizeF() * 0.85))
        bold.setBold(True)

        span = self.span
        width = max(1.0, self.width() - self.LEFT - self.RIGHT)
        height = max(10.0, (self.height() - self.BOTTOM - len(panes) * (self.TOP + self.GAP))
                     / len(panes))
        y0 = 0.0
        for series in panes:
            rect = QRectF(self.LEFT, y0 + self.TOP, width, height)
            self._pane(p, series, rect, y0, span, (small, bold), (text, muted, grid))
            y0 = rect.bottom() + self.GAP
        bottom = y0 - self.GAP
        p.setFont(small)
        draw_time_axis(p, self.LEFT, width, self.TOP, bottom, span, grid, muted, self.cursor)
        if self.cursor is not None:
            x = self.LEFT + self.cursor / span * width
            p.setPen(QPen(text, 1.2, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, self.TOP - 4), QPointF(x, bottom))
            label = QRectF(min(max(x - 60, 0), self.width() - 120), bottom + 4, 120, 26)
            p.setPen(text)
            p.setFont(bold)
            p.drawText(label, Qt.AlignmentFlag.AlignCenter, format_elapsed(self.cursor))
        p.end()

    def _pane(self, p: QPainter, series: Series, rect: QRectF, y0: float, span: float,
              fonts: tuple[QFont, QFont], inks: tuple[QColor, QColor, QColor]) -> None:
        small, bold = fonts
        text, muted, grid = inks
        lines = [line for line in self.lines if series.key in line.data]
        values = [v for line in lines for _, v in line.data[series.key]]
        lo, hi = min(values), max(values)
        pad = (hi - lo) * 0.08 or max(abs(hi) * 0.05, 10 ** -series.digits * 5, 0.01)
        floor = 0.0 if series.key in ("capacity", "current") else lo - pad
        lo, hi = max(lo - pad, floor), hi + pad

        def xy(t: float, v: float) -> QPointF:
            return QPointF(rect.left() + t / span * rect.width(),
                           rect.bottom() - (v - lo) / (hi - lo) * rect.height())

        p.setFont(bold)
        p.setPen(text)
        p.drawText(QPointF(rect.left(), y0 + self.TOP - 10), f"{series.title} ({series.unit})")
        if self.cursor is not None:
            shown = [f"{letter} {'–' if v is None else format(v, f'.{series.digits}f')}"
                     for letter, v in self.values_at(series.key, self.cursor)]
            p.drawText(QRectF(rect.left(), y0, rect.width(), self.TOP - 4),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, "     ".join(shown))
        p.setFont(small)
        draw_grid(p, rect, lo, hi, series.digits, grid, muted)

        ends: list[tuple[QPointF, str]] = []
        for line in lines:
            points = line.data[series.key]
            path = QPainterPath(xy(*points[0]))
            for t, v in points[1:]:  # a value holds until the next one
                path.lineTo(xy(t, 0).x(), path.currentPosition().y())
                path.lineTo(xy(t, v))
            path.lineTo(xy(line.length, 0).x(), path.currentPosition().y())
            p.setPen(line_pen(line.index, self.palette()))
            p.drawPath(path)
            ends.append((path.currentPosition(), LETTERS[line.index]))
        # The letter at each line's end, moved apart where ends meet.
        p.setFont(bold)
        p.setPen(text)
        placed: list[QPointF] = []
        for end, letter in sorted(ends, key=lambda e: e[0].y()):
            y = end.y()
            for other in placed:
                if abs(other.x() - end.x()) < 22 and y - other.y() < 20:
                    y = other.y() + 20
            placed.append(QPointF(end.x(), y))
            box = QRectF(end.x() + 4, y - 10, 18, 20)
            p.fillRect(box, self.palette().color(QPalette.ColorRole.Window))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, letter)


class CompareDialog(QDialog):
    def __init__(self, service, runs: list[Run], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from .history_ui import run_title

        self.service = service
        self.runs = sorted(runs, key=lambda r: r.start)[:MAX_RUNS]
        self.loaded: dict[str, Run] = {}
        self.setWindowTitle("Compare runs")
        root = QVBoxLayout(self)
        self.notes: dict[str, QLabel] = {}
        for i, run in enumerate(self.runs):
            row = QHBoxLayout()
            title = QLabel(run_title(run))
            title.setWordWrap(True)
            note = QLabel("Loading…")
            note.setObjectName("muted")
            self.notes[run.run_id] = note
            row.addWidget(LineSample(i))
            row.addWidget(title, 1)
            row.addWidget(note)
            root.addLayout(row)
        self.chart = CompareChart()
        root.addWidget(self.chart, 1)
        foot = QHBoxLayout()
        hint = QLabel("Every run starts at 0:00. Touch or drag to read values; double-tap to clear.")
        hint.setObjectName("caption")
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        foot.addWidget(hint, 1)
        foot.addWidget(close)
        root.addLayout(foot)
        service.curve_ready.connect(self._curve)
        for run in self.runs:
            if run.curve:
                self._curve(run)
            else:
                service.load_curve(run)

    def _curve(self, run: Run) -> None:
        if run.run_id not in self.notes:
            return
        self.loaded[run.run_id] = run
        self.notes[run.run_id].setText("" if any(run.curve.values()) else "No readings saved")
        self.chart.set_lines([Line.of(i, self.loaded[r.run_id]) for i, r in enumerate(self.runs)
                              if r.run_id in self.loaded])
        if len(self.loaded) == len(self.runs):
            self.chart.empty_text = "No readings recorded for these runs"

    def done(self, result: int) -> None:
        try:
            self.service.curve_ready.disconnect(self._curve)
        except (RuntimeError, TypeError):
            pass
        super().done(result)
