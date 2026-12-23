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
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import chemistry as chem
from .charger import SLOTS
from .ha import REFUSED, STARTED, UNSURE
from .preset_files import MAX_NAME, free_name
from .presets import Preset

if TYPE_CHECKING:
    from .app import MainWindow

SAME_CELLS = ("The charger can't tell battery types apart. Every cell you ticked "
              "must match this preset.")
# The charger takes a while to report a new run, and Home Assistant polls it every 5 s
# (10 s before integration 0.6.1).
SETTLE_S = 30


def confirm_text(preset: Preset, slots: list[int], empty: set[int]) -> str:
    count = f"{len(slots)} slot" + ("s" if len(slots) != 1 else "")
    currents = []
    sets = chem.sets_currents(preset.operation)
    if sets and chem.uses_charge(preset.operation):
        currents.append(f"charge at {preset.charge_current:g}\u00a0A")
    if sets and chem.uses_discharge(preset.operation):
        currents.append(f"discharge at {preset.discharge_current:g}\u00a0A")
    what = chem.label(preset.battery_type)
    if preset.operation not in ("charge", "discharge"):
        what += f" {chem.operation_label(preset.operation).lower()}"
    what = ", ".join([what, *currents])
    lines = [f"Start “{preset.name}” on {count}?", ""]
    for slot in slots:
        lines.append(f"Slot {slot}: {what}" + (" (looks empty)" if slot in empty else ""))
    return "\n".join([*lines, "", SAME_CELLS])


CHANGE_LABELS = {"capacity": ("Capacity", "mAh"), "charge_current": ("Charge current", "A"),
                 "discharge_current": ("Discharge current", "A")}


def suggest_name(preset: Preset, changes: dict[str, float], taken: set[str]) -> str:
    """A name for a changed copy: the old one plus what's different."""
    parts = []
    if "capacity" in changes:
        parts.append(f"{changes['capacity']:g} mAh")
    both = chem.uses_charge(preset.operation) and chem.uses_discharge(preset.operation)
    for key, word in (("charge_current", "chg "), ("discharge_current", "dchg ")):
        if key in changes:
            parts.append(f"{word if both else ''}{changes[key]:g} A")
    name = f"{preset.name.strip()} {', '.join(parts)}"[:MAX_NAME - 10]
    return free_name(name, taken) if name in taken else name


class SaveChangesDialog(QDialog):
    """The numbers were changed: keep them as a new preset, or in the current one?"""

    NEW, UPDATE = "new", "update"

    def __init__(self, preset: Preset, changes: dict[str, float], taken: set[str],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.taken = taken
        self.choice: str | None = None  # None = cancelled
        self.setWindowTitle("Save the changes?")
        self.setMinimumWidth(820)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)
        lines = [f"You changed “{preset.name}”:"]
        for key, value in changes.items():
            label, unit = CHANGE_LABELS[key]
            lines.append(f"{label}: {getattr(preset, key):g} → {value:g} {unit}")
        text = QLabel("\n".join(lines))
        text.setTextFormat(Qt.TextFormat.PlainText)
        text.setWordWrap(True)
        root.addWidget(text)
        root.addWidget(QLabel("Name for a new preset"))
        self.name = QLineEdit(suggest_name(preset, changes, taken))
        self.name.setMaxLength(MAX_NAME)
        self.name.textChanged.connect(self._check)
        root.addWidget(self.name)
        self.problem = QLabel("")
        self.problem.setObjectName("error")
        root.addWidget(self.problem)
        hint = QLabel("Updating the current preset changes it for every slot that uses it. "
                      "Nothing starts until you confirm in the next step.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        root.addWidget(hint)
        row = QHBoxLayout()
        self.new_btn = QPushButton("Save as new preset")
        self.new_btn.setObjectName("start")
        self.new_btn.setDefault(True)
        self.new_btn.clicked.connect(lambda: self._pick(self.NEW))
        self.update_btn = QPushButton("Update current preset")
        self.update_btn.setAutoDefault(False)
        self.update_btn.clicked.connect(lambda: self._pick(self.UPDATE))
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addStretch()
        for button in (self.new_btn, self.update_btn, cancel):
            row.addWidget(button)
        root.addLayout(row)
        self._check()

    def new_name(self) -> str:
        return " ".join(self.name.text().split())

    def _check(self, *_: object) -> None:
        name = self.new_name()
        problem = "" if name else "Give the new preset a name."
        if name in self.taken:
            problem = "Another preset already has this name."
        self.problem.setText(problem)
        self.new_btn.setEnabled(not problem)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()


class StartSeveralDialog(QDialog):
    def __init__(self, main: "MainWindow") -> None:
        super().__init__(main)
        self.main = weakref.proxy(main)
        self.setWindowTitle("Start several slots")
        from .app import fit_to_screen, show_value  # app imports this module

        fit_to_screen(self, 1200, 860)
        self._show_value = show_value
        self._waiting: list[int] = []  # slots still to be sent
        self._sending: int | None = None
        self._running_preset: Preset | None = None
        self.outcomes: dict[int, tuple[str, str]] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)
        self.preset = QComboBox()
        self.preset.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.preset.addItems(main.presets.names())
        self.preset.currentTextChanged.connect(self._load)
        self.edit_btn = QPushButton("Edit presets")
        self.edit_btn.setAutoDefault(False)
        self.edit_btn.clicked.connect(self._edit_presets)
        pick = QHBoxLayout()
        pick.addWidget(self.preset, 1)
        pick.addWidget(self.edit_btn)

        # The numbers that differ most between cells, so they can be set here.
        self.capacity = QSpinBox()
        self.capacity.setSingleStep(50)
        self.charge = QDoubleSpinBox()
        self.discharge = QDoubleSpinBox()
        for box in (self.charge, self.discharge):
            box.setSingleStep(0.05)
        self.fields: dict[str, QSpinBox | QDoubleSpinBox] = {
            "capacity": self.capacity, "charge_current": self.charge,
            "discharge_current": self.discharge,
        }
        self._shown: dict[str, float] = {}  # what the fields held when the preset was loaded
        self.boxes: dict[str, QWidget] = {}
        numbers = QHBoxLayout()
        numbers.setSpacing(24)
        for key, box in self.fields.items():
            label, unit = CHANGE_LABELS[key]
            box.setSuffix(f" {unit}")
            box.valueChanged.connect(self.refresh)
            holder = QWidget()
            column = QVBoxLayout(holder)
            column.setContentsMargins(0, 0, 0, 0)
            column.addWidget(QLabel(label))
            column.addWidget(box)
            self.boxes[key] = holder
            numbers.addWidget(holder, 1)
        self.hint = QLabel("")
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        root.addLayout(pick)
        root.addLayout(numbers)
        root.addWidget(self.hint)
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
        self._load()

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
        """The picked preset as it is saved."""
        return self.main.presets.get(self.preset.currentText())

    def changes(self) -> dict[str, float]:
        """The numbers that were changed here, compared with what was loaded."""
        return {key: round(box.value(), 2) for key, box in self.fields.items()
                if not self.boxes[key].isHidden() and box.value() != self._shown.get(key)}

    def _edited(self) -> Preset | None:
        """The picked preset with the numbers changed here."""
        preset = self._preset()
        return preset and Preset(**{**asdict(preset), **self.changes()})

    def _load(self, *_: object) -> None:
        """Show the picked preset's numbers."""
        preset = self._preset()
        operation = preset.operation if preset else "charge"
        limits = {"capacity": chem.CAPACITY_MAH, "charge_current": chem.CHARGE_A,
                  "discharge_current": chem.DISCHARGE_A}
        sets = chem.sets_currents(operation)
        visible = {"capacity": True, "charge_current": sets and chem.uses_charge(operation),
                   "discharge_current": sets and chem.uses_discharge(operation)}
        for key, box in self.fields.items():
            self.boxes[key].setVisible(preset is not None and visible[key])
            if preset is not None:
                box.blockSignals(True)
                self._show_value(box, getattr(preset, key), *limits[key])
                box.blockSignals(False)
            self._shown[key] = box.value()
        self.hint.setText(chem.capacity_hint(operation) if preset else "")
        self.refresh()

    def _refill(self, name: str) -> None:
        """The preset list changed: show it again with this one picked."""
        self.preset.blockSignals(True)
        self.preset.clear()
        self.preset.addItems(self.main.presets.names())
        self.preset.setCurrentIndex(max(0, self.preset.findText(name)))
        self.preset.blockSignals(False)

    def _edit_presets(self) -> None:
        before = self._preset()
        picked = self.main.edit_presets(select=self.preset.currentText(), parent=self)
        if picked is None:
            return
        self._refill(picked)
        if self._preset() != before:  # otherwise numbers typed here stay
            self._load()
        self.refresh()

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
        preset = self._edited()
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
        for widget in (self.preset, self.edit_btn, *self.fields.values()):
            widget.setEnabled(not self.busy)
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
        for box in self.fields.values():
            box.interpretText()  # a number that is still being typed
        slots = self.ticked()
        preset = self._edited()
        if preset is None or preset.problems() or not slots or self.busy:
            return
        if self.changes():
            preset = self._save_changes()
            if preset is None:
                return
            # The slots kept reporting while the question was open.
            slots = self.ticked()
            if not slots or not self.start.isEnabled():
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

    def _save_changes(self) -> Preset | None:
        """Ask where the changed numbers go; None when cancelled (they stay in the fields)."""
        saved, changes = self._preset(), self.changes()
        store = self.main.presets
        dialog = SaveChangesDialog(saved, changes, {n.strip() for n in store.names()}, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.choice is None:
            return None
        new = Preset(**{**asdict(saved), **changes})
        before = list(store.presets)
        index = store.presets.index(saved)
        if dialog.choice == SaveChangesDialog.UPDATE:
            store.presets[index] = new
        else:
            new.name = dialog.new_name()
            store.presets.insert(index + 1, new)
        try:
            store.save()
        except OSError as err:
            store.presets = before
            QMessageBox.warning(self, "Start several slots", "Nothing was started: the preset "
                                f"couldn't be saved ({err.strerror or err}).")
            return None
        self.main._fill_presets()
        self._refill(new.name)
        self._load()
        return new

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
            # Otherwise the card's Start would send the preset it showed before.
            self.main.show_started(slot, self._running_preset.name)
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
