"""The calibration check: the charger's voltage next to your meter's, slot by slot."""
from __future__ import annotations

import time
import weakref
from datetime import datetime
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import calibration as cal
from .charger import SLOTS, SlotReading, read_slot

if TYPE_CHECKING:
    from .app import MainWindow

RESULTS = {cal.OK: "Within rating", cal.ADJUST: "Outside rating", cal.BEYOND: "Over 0.1 V off"}


def _volts(mv: int) -> str:
    return f"{mv / 1000:.3f} V"


def _when(iso: str, form: str = "%b %-d, %Y, %-I:%M %p") -> str:
    try:
        return datetime.fromisoformat(iso).strftime(form)
    except ValueError:
        return iso


class CalibrationDialog(QDialog):
    COLUMNS = ["Date", "Charger", "Meter", "Difference", "Result"]

    def __init__(self, main: "MainWindow", parent: QWidget | None = None) -> None:
        super().__init__(parent or main)
        self.main = weakref.proxy(main)
        self.log = cal.CheckLog()
        self.slot = SLOTS[0]
        self.watches = {s: cal.SteadyWatch() for s in SLOTS}
        self.running = {s: cal.SlotCheck() for s in SLOTS}
        self.was_adjusted: set[int] = set()  # slots ticked as adjusted, until the check is saved
        self.messages: dict[int, tuple[str, str]] = {}  # slot -> (result, what to do)
        self.setWindowTitle("Check calibration")

        root = QVBoxLayout(self)
        root.setSpacing(12)
        intro = QLabel("Compare the charger's voltage with a good meter. The charger is rated "
                       f"to ±{cal.RATED_MV} mV. This only reads: nothing is sent to the charger.")
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        root.addWidget(intro)

        tiles = QHBoxLayout()
        self.tiles: dict[int, QPushButton] = {}
        for slot in SLOTS:
            tile = QPushButton()
            tile.setObjectName("tile")
            tile.setCheckable(True)
            tile.setAutoExclusive(True)
            tile.setAutoDefault(False)
            tile.setMinimumHeight(128)
            tile.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            tile.setProperty("slot", slot)
            tile.clicked.connect(self._tile_clicked)
            self.tiles[slot] = tile
            tiles.addWidget(tile, 1)
        root.addLayout(tiles)

        self.how = QLabel()
        self.how.setWordWrap(True)
        root.addWidget(self.how)

        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        for col, text in enumerate(("Charger", "Your meter (V)")):
            caption = QLabel(text)
            caption.setObjectName("caption")
            grid.addWidget(caption, 0, col)
        self.reading = QLabel("–")
        self.reading.setObjectName("value")
        self.reading.setMinimumWidth(150)
        self.meter = QLineEdit()
        self.meter.setPlaceholderText("like 1.312")
        self.meter.setInputMethodHints(Qt.InputMethodHint.ImhFormattedNumbersOnly)
        self.meter.setFixedWidth(200)
        self.meter.textChanged.connect(self._refresh_entry)
        self.meter.returnPressed.connect(self.record)
        self.save = QPushButton("Compare")
        self.save.setAutoDefault(False)
        self.save.clicked.connect(self.record)
        self.state = QLabel()
        self.state.setObjectName("muted")
        self.state.setWordWrap(True)
        grid.addWidget(self.reading, 1, 0)
        grid.addWidget(self.meter, 1, 1)
        grid.addWidget(self.save, 1, 2)
        grid.addWidget(self.state, 1, 3)
        grid.setColumnStretch(3, 1)
        root.addLayout(grid)
        self.adjusted = QCheckBox("I adjusted this slot on the charger since its last check")
        self.adjusted.clicked.connect(self._adjusted_clicked)
        root.addWidget(self.adjusted)

        self.result = QLabel()
        self.result.setWordWrap(True)
        self.result.setStyleSheet("font-weight: 600;")
        self.todo = QLabel()
        self.todo.setWordWrap(True)
        root.addWidget(self.result)
        root.addWidget(self.todo)

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(140)
        root.addWidget(self.table, 1)

        row = QHBoxLayout()
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        row.addStretch()
        row.addWidget(close)
        root.addLayout(row)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)
        self._timer.start(1000)
        self.tick()
        # Start on a slot that can be checked, if there is one.
        ready = [s for s in SLOTS if not cal.blocked(self._read(s))]
        self.choose(ready[0] if ready else SLOTS[0])

    # ----- readings -----

    def _read(self, slot: int) -> SlotReading:
        if not self.main.online:  # the last known states are stale then
            return SlotReading(slot)
        return read_slot(slot, self.main.charger, self.main.states)

    @staticmethod
    def _mv(reading: SlotReading) -> int | None:
        return None if cal.blocked(reading) else round(reading.voltage * 1000)

    def tick(self) -> None:
        now = time.monotonic()
        for slot in SLOTS:
            self.watches[slot].add(now, self._mv(self._read(slot)))
        self.refresh()

    def _wait_text(self, slot: int) -> str:
        reading = self._read(slot)
        if reason := cal.blocked(reading):
            return reason
        wait = self.watches[slot].wait_s(time.monotonic())
        if wait is None:
            return "Waiting for a reading"
        return f"Settling: {wait:.0f} s" if wait >= 0.5 else "Steady: ready to compare"

    def ready(self, slot: int) -> bool:
        wait = self.watches[slot].wait_s(time.monotonic())
        return not cal.blocked(self._read(slot)) and wait is not None and wait < 0.5

    # ----- screen -----

    def _tile_clicked(self) -> None:
        self.choose(self.sender().property("slot"))

    def choose(self, slot: int) -> None:
        self.slot = slot
        self.tiles[slot].setChecked(True)
        self.meter.clear()
        self.how.setText(
            f"Set your meter to DC volts and touch the probes to slot {slot}'s metal contacts, "
            "not to the cell. Type what it shows, then press Compare while it's still showing.")
        self._show_slot()
        self.refresh()
        self.meter.setFocus()

    def _show_slot(self) -> None:
        last = self.log.last(self.slot)
        self.adjusted.setChecked(self.slot in self.was_adjusted)
        self.adjusted.setVisible(last is not None and last.verdict == cal.ADJUST)
        result, todo = self.messages.get(self.slot, ("", ""))
        self.result.setText(result)
        self.result.setVisible(bool(result))
        self.todo.setText(todo)
        self.todo.setVisible(bool(todo))
        checks = list(reversed(self.log.of(self.slot)))
        self.table.setRowCount(max(1, len(checks)))
        self.table.clearSpans()
        if not checks:
            self.table.setSpan(0, 0, 1, len(self.COLUMNS))
            self.table.setItem(0, 0, QTableWidgetItem(f"Slot {self.slot} hasn't been checked yet."))
        for row, check in enumerate(checks):
            text = RESULTS.get(check.verdict, check.verdict)
            if check.adjusted and check.before_mv is not None:
                text += f" (was {check.before_mv:+d} mV, adjusted)"
            for col, cell in enumerate((_when(check.when), _volts(check.charger_mv),
                                        _volts(check.meter_mv), f"{check.error_mv:+d} mV", text)):
                self.table.setItem(row, col, QTableWidgetItem(cell))

    def refresh(self) -> None:
        for slot, tile in self.tiles.items():
            reading = self._read(slot)
            volts = f" · {reading.voltage:.3f} V" if not cal.blocked(reading) else ""
            last = self.log.last(slot)
            note = (f"Last: {last.error_mv:+d} mV, {_when(last.when, '%b %-d, %Y')}"
                    if last else "Not checked yet")
            tile.setText(f"Slot {slot}{volts}\n{self._wait_text(slot).split(':')[0]}\n{note}")
        reading = self._read(self.slot)
        self.reading.setText("–" if cal.blocked(reading) else f"{reading.voltage:.3f} V")
        self._refresh_entry()

    def _refresh_entry(self) -> None:
        self.save.setEnabled(self.ready(self.slot) and bool(self.meter.text().strip()))
        self.state.setText(self._wait_text(self.slot))

    # ----- comparing -----

    def _adjusted_clicked(self, on: bool) -> None:
        (self.was_adjusted.add if on else self.was_adjusted.discard)(self.slot)

    def record(self) -> None:
        slot = self.slot
        if not self.ready(slot) or not self.meter.text().strip():
            return
        charger_mv = self._mv(self._read(slot))
        try:
            meter_mv = cal.parse_meter(self.meter.text())
        except ValueError as err:
            self._say(str(err))
            return
        run = self.running[slot]
        first = run.first
        verdict = run.submit(charger_mv, meter_mv)
        error = charger_mv - meter_mv
        self.meter.clear()
        if verdict == cal.AGAIN:
            self._say(f"The charger reads {cal.off_by(error)}. That's outside its rating, so "
                      "measure once more.",
                      "Lift the probes, press them firmly on the contacts again, and type the new "
                      "reading.")
            return
        if verdict == cal.DISAGREE:
            self._say("The two readings don't agree, so neither was saved. Start again.",
                      "Check that the probes touch the slot's metal contacts, the meter is on DC "
                      "volts, and the cell has rested.")
            return
        last = self.log.last(slot)
        adjusted = slot in self.was_adjusted and last is not None
        check = cal.Check(datetime.now().astimezone().isoformat(timespec="seconds"), slot,
                          charger_mv, meter_mv, verdict,
                          *(first or (None, None)), adjusted=adjusted,
                          before_mv=last.error_mv if adjusted else None)
        try:
            self.log.add(check)
        except OSError as err:
            self.running[slot] = cal.SlotCheck()
            self._say(f"This check couldn't be saved: {err.strerror or err}.")
            return
        self.running[slot] = cal.SlotCheck()
        self.was_adjusted.discard(slot)
        found = f"Slot {slot} reads {cal.off_by(error)}."
        if verdict == cal.OK:
            self._say(f"{found} That's within its ±{cal.RATED_MV} mV rating: no adjustment needed.")
        elif verdict == cal.BEYOND:
            self._say(f"{found} Both readings say so, and it's more than the 0.1 V the charger "
                      "can correct.",
                      "Don't adjust it. Check the meter against another one, then ask SkyRC about "
                      "the charger.")
        else:
            self._say(f"{found} Both readings are outside its ±{cal.RATED_MV} mV rating.",
                      cal.adjust_steps(check))

    def _say(self, result: str, todo: str = "") -> None:
        self.messages[self.slot] = (result, todo)
        self._show_slot()
        self.refresh()
        self.meter.setFocus()

    def done(self, result: int) -> None:
        self._timer.stop()
        super().done(result)
