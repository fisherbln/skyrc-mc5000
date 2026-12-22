"""Start several slots with one preset, one start_program call per slot."""
from __future__ import annotations

import time
import weakref
from dataclasses import asdict
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from . import chemistry as chem
from .charger import SLOTS
from .ha import REFUSED, STARTED, UNSURE
from .presets import Preset

if TYPE_CHECKING:
    from .app import MainWindow

SAME_CELLS = ("The charger can't tell battery types apart. Every cell you ticked "
              "must match this preset.")
# The charger takes a while to report a new run, and Home Assistant polls it every 10 s.
SETTLE_S = 30


def confirm_text(preset: Preset, slots: list[int], empty: set[int]) -> str:
    count = f"{len(slots)} slot" + ("s" if len(slots) != 1 else "")
    currents = []
    if chem.uses_charge(preset.operation):
        currents.append(f"charge at {preset.charge_current:g}\u00a0A")
    if chem.uses_discharge(preset.operation):
        currents.append(f"discharge at {preset.discharge_current:g}\u00a0A")
    what = chem.label(preset.battery_type)
    if preset.operation not in ("charge", "discharge"):
        what += f" {chem.operation_label(preset.operation).lower()}"
    what = ", ".join([what, *currents])
    lines = [f"Start “{preset.name}” on {count}?", ""]
    for slot in slots:
        lines.append(f"Slot {slot}: {what}" + (" (looks empty)" if slot in empty else ""))
    return "\n".join([*lines, "", SAME_CELLS])


class StartSeveralDialog(QDialog):
    def __init__(self, main: "MainWindow") -> None:
        super().__init__(main)
        self.main = weakref.proxy(main)
        self.setWindowTitle("Start several slots")
        self.resize(1200, 720)
        self._waiting: list[int] = []  # slots still to be sent
        self._sending: int | None = None
        self._running_preset: Preset | None = None
        self.outcomes: dict[int, tuple[str, str]] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)
        self.preset = QComboBox()
        self.preset.addItems(main.presets.names())
        self.preset.currentTextChanged.connect(self.refresh)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        root.addWidget(self.preset)
        root.addWidget(self.summary)

        grid = QGridLayout()
        grid.setSpacing(14)
        self.tiles: dict[int, QPushButton] = {}
        for i, slot in enumerate(SLOTS):
            tile = QPushButton()
            tile.setObjectName("tile")
            tile.setCheckable(True)
            tile.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            tile.toggled.connect(self.refresh)
            self.tiles[slot] = tile
            grid.addWidget(tile, i // 2, i % 2)
        root.addLayout(grid, 1)

        # Full messages go here, where they can wrap; a button can't wrap its text.
        self.report = QLabel("")
        self.report.setTextFormat(Qt.TextFormat.PlainText)
        self.report.setWordWrap(True)
        root.addWidget(self.report)
        self.warning = QLabel(SAME_CELLS)
        self.warning.setWordWrap(True)
        root.addWidget(self.warning)
        self.blocked = QLabel("")
        self.blocked.setObjectName("error")
        self.blocked.setTextFormat(Qt.TextFormat.PlainText)
        self.blocked.setWordWrap(True)
        root.addWidget(self.blocked)

        row = QHBoxLayout()
        self.start = QPushButton("Start")
        self.start.setObjectName("start")
        self.start.setAutoDefault(False)
        self.start.clicked.connect(self._start)
        self.close_btn = QPushButton("Close")
        self.close_btn.setAutoDefault(False)
        self.close_btn.clicked.connect(self.reject)
        row.addStretch()
        row.addWidget(self.start)
        row.addWidget(self.close_btn)
        root.addLayout(row)

        main.client.start_result.connect(self._result)
        # Frees a tile again once its settling time is over.
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(2000)
        self.refresh()

    # ----- what can be ticked -----

    @property
    def busy(self) -> bool:
        return self._sending is not None

    def ticked(self) -> list[int]:
        return [slot for slot, tile in self.tiles.items() if tile.isChecked()]

    def why_not(self, slot: int) -> str:
        """Why a slot can't be started now; empty when it can."""
        reading = self.main.cards[slot].reading
        if not self.main.online or not reading.available:
            return "Unavailable"
        if reading.active:
            return chem.STATUS_LABELS.get(reading.status or "", "Running")
        if time.monotonic() - self.main.last_start.get(slot, float("-inf")) < SETTLE_S:
            return "Just started"
        return ""

    def _preset(self) -> Preset | None:
        return self.main.presets.get(self.preset.currentText())

    def refresh(self, *_: object) -> None:
        for slot, tile in self.tiles.items():
            why = self.why_not(slot)
            reading = self.main.cards[slot].reading
            if why and tile.isChecked() and not self.busy:
                tile.blockSignals(True)
                tile.setChecked(False)
                tile.blockSignals(False)
            tile.setEnabled(not why and not self.busy)
            if why == "Just started" and self.outcomes.get(slot, ("",))[0] == UNSURE:
                why = "May be running"
            state = why or chem.STATUS_LABELS.get(reading.status or "", "Idle")
            if reading.available and reading.voltage is not None:
                state += f" · {reading.voltage:.3f} V"
            if not why and reading.looks_empty:
                state += " · looks empty"
            tile.setText(f"{'✓  ' if tile.isChecked() else ''}Slot {slot}\n{state}"
                         + self._outcome_text(slot))
        report = self._report()
        self.report.setText(report)
        self.report.setVisible(bool(report))
        preset = self._preset()
        problem = "Add a preset first." if preset is None else ""
        if preset is not None:
            self.summary.setText(preset.summary() + (f"\n{preset.note}" if preset.note else ""))
            if preset.problems():
                problem = "Fix this preset first: " + " ".join(preset.problems())
            else:
                problem = self.main.cannot_start(preset)
        self.blocked.setText(problem)
        self.blocked.setVisible(bool(problem))
        count = len(self.ticked())
        self.preset.setEnabled(not self.busy)
        self.start.setEnabled(bool(count and not problem and not self.busy))
        if self.busy:
            self.start.setText("Starting…")
        else:
            self.start.setText(f"Start {count} slot{'s' if count != 1 else ''}" if count else "Start")
        self.close_btn.setText("Don't start the rest" if self._waiting else "Close")
        self.close_btn.setEnabled(bool(self._waiting) or not self.busy)

    def _outcome_text(self, slot: int) -> str:
        if slot == self._sending:
            return "\nStarting…"
        if slot in self._waiting:
            return "\nWaiting…"
        if slot not in self.outcomes:
            return ""
        return {STARTED: "\nStarted", REFUSED: "\nNot started",
                UNSURE: "\nNot confirmed: check the charger"}[self.outcomes[slot][0]]

    def _report(self) -> str:
        """What went wrong, slot by slot."""
        leads = {REFUSED: "not started", UNSURE: "not confirmed, so check the charger"}
        return "\n".join(
            f"Slot {slot} {leads[outcome]}: {message[:300]}"
            for slot, (outcome, message) in sorted(self.outcomes.items()) if outcome in leads
        )

    # ----- starting -----

    def _start(self) -> None:
        preset, slots = self._preset(), self.ticked()
        if preset is None or not slots or self.busy:
            return
        empty = {s for s in slots if self.main.cards[s].reading.looks_empty}
        box = QMessageBox(QMessageBox.Icon.Question, "Start several slots",
                          confirm_text(preset, slots, empty),
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setStyleSheet("QLabel#qt_msgbox_label { min-width: 620px; }")
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if box.exec() == QMessageBox.StandardButton.Yes:
            self.send(preset, slots)

    def send(self, preset: Preset, slots: list[int]) -> None:
        self._running_preset = Preset(**asdict(preset))
        self._waiting = list(slots)
        self.outcomes = {}
        self._next()

    def _next(self) -> None:
        """Send the next slot, after checking again that it can be started."""
        while self._waiting:
            slot = self._waiting.pop(0)
            why = self.why_not(slot)
            if why:
                self.outcomes[slot] = (REFUSED, f"The slot changed first: {why.lower()}")
                continue
            self._sending = slot
            self.main.start_preset_checked(slot, self._running_preset)
            self.refresh()
            return
        self._sending = None
        for tile in self.tiles.values():
            tile.blockSignals(True)
            tile.setChecked(False)
            tile.blockSignals(False)
        self.refresh()

    def _result(self, slot: int, outcome: str, message: str) -> None:
        if slot != self._sending:
            return
        self.outcomes[slot] = (outcome, message)
        if outcome in (STARTED, UNSURE):
            self.main.last_start[slot] = time.monotonic()
        self._next()

    def reject(self) -> None:
        if self._waiting:
            for slot in self._waiting:
                self.outcomes[slot] = (REFUSED, "You stopped before this slot")
            self._waiting = []
            self.refresh()
        elif not self.busy:
            super().reject()

    def done(self, result: int) -> None:
        self._timer.stop()
        try:
            self.main.client.start_result.disconnect(self._result)
        except (RuntimeError, TypeError):
            pass
        super().done(result)
