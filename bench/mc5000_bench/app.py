"""MC5000 Bench: a touch-friendly controller for a SkyRC MC5000 in Home Assistant."""
from __future__ import annotations

import argparse
import sys
import time
import weakref
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, QTimer, Qt
from PySide6.QtGui import QFont, QIcon, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from . import chemistry as chem
from .charger import (
    SLOTS,
    read_usb,
    ChargerEntities,
    RunResult,
    RunTracker,
    SlotReading,
    error_label,
    format_elapsed,
    read_firmware,
    read_slot,
)
from .calibration_ui import CalibrationDialog
from .config import config_dir, load_json, load_settings, save_json, save_settings, Settings
from .export import documents_dir
from .ha import HaClient
from .history_ui import CurveDialog, HistoryDialog, HistoryService
from .import_ui import ImportDialog
from .preset_files import PresetFileError, export_text, read_file
from .presets import Preset, PresetStore
from .start_several import StartSeveralDialog

STATUS_COLORS = {
    "charging": "#1e88e5",
    "discharging": "#fb8c00",
    "resting": "#8e8e93",
    "done": "#43a047",
    "ready": "#8e8e93",
    "standby": "#8e8e93",
    "error": "#e53935",
    "offline": "#8e8e93",
}

STYLE = """
QWidget { font-size: 15pt; }
QFrame#card { border: 1px solid palette(mid); border-radius: 16px; background: palette(base); }
QLabel#slotTitle { font-size: 22pt; font-weight: 600; }
QLabel#chip { border-radius: 12px; padding: 4px 14px; color: white; font-weight: 600; font-size: 13pt; }
QLabel#value { font-size: 26pt; font-weight: 600; }
QLabel#caption { color: palette(placeholder-text); font-size: 11pt; }
QLabel#muted { color: palette(placeholder-text); font-size: 12pt; }
QLabel#error { color: #e53935; font-weight: 600; }
QLabel#banner { background: #fb8c00; color: white; border-radius: 10px; padding: 8px 14px; }
QPushButton { min-height: 52px; padding: 0 22px; border-radius: 12px;
              background: palette(button); border: 1px solid palette(mid); }
QPushButton:pressed { background: palette(midlight); }
QPushButton:disabled { color: palette(placeholder-text); border-color: palette(midlight); }
QPushButton#start { background: #1e88e5; border-color: #1e88e5; color: white; font-weight: 600; }
QPushButton#start:pressed { background: #1565c0; }
QPushButton#start:disabled { background: palette(midlight); border-color: palette(midlight);
                             color: palette(placeholder-text); }
QPushButton#stop { font-weight: 600; color: #e53935; border-color: #e53935; }
QPushButton#stop:disabled { color: palette(placeholder-text); border-color: palette(midlight); }
QPushButton#small { min-height: 40px; padding: 0 16px; font-size: 13pt; }
QPushButton#tile { font-size: 17pt; padding: 14px 22px; text-align: left; border-width: 2px; }
QPushButton#tile:checked { border-color: #1e88e5; background: palette(base); font-weight: 600; }
QComboBox { min-height: 52px; padding: 0 12px; }
QTableWidget { font-size: 13pt; }
QComboBox QAbstractItemView::item { min-height: 48px; }
QListWidget::item { min-height: 48px; padding: 0 8px; }
QSpinBox, QDoubleSpinBox, QLineEdit { min-height: 48px; }
"""


def _fmt(value: float | None, unit: str, digits: int) -> str:
    if value is None:
        return "–"
    return f"{value:.{digits}f} {unit}"


class ElidedLabel(QLabel):
    """A one-line label that shortens its text with … instead of widening the window."""

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt name
        return QSize(self.fontMetrics().averageCharWidth() * 12, super().minimumSizeHint().height())

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt name
        painter = QPainter(self)
        text = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                         text)


class SlotCard(QFrame):
    def __init__(self, slot: int, window: "MainWindow") -> None:
        super().__init__()
        self.slot = slot
        # A weak link back to the window: a reference cycle between Qt widgets
        # can crash PySide when Python's garbage collector breaks it.
        self.main = weakref.proxy(window)
        self.reading = SlotReading(slot)
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(10)

        top = QHBoxLayout()
        title = QLabel(f"Slot {slot}")
        title.setObjectName("slotTitle")
        self.chip = QLabel("Offline")
        self.chip.setObjectName("chip")
        self.curve = QPushButton("Curve")
        self.curve.setObjectName("small")
        self.curve.clicked.connect(self._show_curve)
        top.addWidget(title)
        top.addStretch()
        top.addWidget(self.chip)
        top.addWidget(self.curve)
        root.addLayout(top)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        self.values: dict[str, QLabel] = {}
        for col, (key, caption) in enumerate(
            [("voltage", "Voltage"), ("current", "Current"), ("capacity", "Capacity"),
             ("elapsed", "Time"), ("resistance", "Resistance")]
        ):
            cap = QLabel(caption)
            cap.setObjectName("caption")
            val = QLabel("–")
            val.setObjectName("value")
            grid.addWidget(cap, 0, col)
            grid.addWidget(val, 1, col)
            self.values[key] = val
        root.addLayout(grid)

        self.program = QLabel("")
        self.program.setObjectName("muted")
        self.error = QLabel("")
        self.error.setObjectName("error")
        self.error.hide()
        self.last = QLabel("")
        self.last.setObjectName("muted")
        root.addWidget(self.program)
        root.addWidget(self.error)
        root.addWidget(self.last)
        root.addStretch()

        controls = QHBoxLayout()
        self.preset = QComboBox()
        self.preset.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.preset.currentTextChanged.connect(self._preset_changed)
        self.start = QPushButton("Start")
        self.start.setObjectName("start")
        self.start.clicked.connect(self._start)
        self.stop = QPushButton("Stop")
        self.stop.setObjectName("stop")
        self.stop.clicked.connect(self._stop)
        controls.addWidget(self.preset, 1)
        controls.addWidget(self.start)
        controls.addWidget(self.stop)
        root.addLayout(controls)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)  # notes can come from a file
        self.summary.setWordWrap(True)
        self.summary.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.summary.setMinimumHeight(self.summary.fontMetrics().lineSpacing() * 2 + 4)
        root.addWidget(self.summary)

    # ----- presets -----

    def set_presets(self, names: list[str], selected: str | None) -> None:
        self.preset.blockSignals(True)
        self.preset.clear()
        self.preset.addItems(names)
        if selected in names:
            self.preset.setCurrentText(selected)
        self.preset.blockSignals(False)
        self._preset_changed(self.preset.currentText(), remember=False)

    def selected_preset(self) -> Preset | None:
        return self.main.presets.get(self.preset.currentText())

    def _preset_changed(self, _name: str, remember: bool = True) -> None:
        preset = self.selected_preset()
        if preset is None:
            self.summary.setText("No presets yet: add one under Presets.")
        else:
            text = preset.summary()
            if preset.note:
                text += f"\n{preset.note}"
            self.summary.setText(text)
        if remember:
            self.main.remember_selection(self.slot, self.preset.currentText())
        self._refresh_buttons()

    # ----- readings -----

    def show_reading(self, reading: SlotReading) -> None:
        self.reading = reading
        if not reading.available:
            self._chip("Offline", "offline")
            for label in self.values.values():
                label.setText("–")
            self.program.setText("")
            self.error.hide()
        else:
            status = reading.status or "standby"
            if reading.error:
                self._chip("Error", "error")
            else:
                self._chip(chem.STATUS_LABELS.get(status, status.title()), status)
            self.values["voltage"].setText(_fmt(reading.voltage, "V", 3))
            current = reading.current
            self.values["current"].setText(_fmt(abs(current) if current is not None else None, "A", 2))
            self.values["capacity"].setText(_fmt(reading.capacity, "mAh", 0))
            self.values["elapsed"].setText(format_elapsed(reading.elapsed_s) if reading.elapsed_s else "–")
            self.values["resistance"].setText(_fmt(reading.resistance, "mΩ", 0))
            if reading.chemistry or reading.operation:
                self.program.setText(
                    f"Charger set to {chem.label(reading.chemistry)} · "
                    f"{chem.operation_label(reading.operation)}"
                )
            if reading.error:
                self.error.setText(error_label(reading.error))
                self.error.show()
            else:
                self.error.hide()
        self._refresh_buttons()

    def show_result(self, result: RunResult | None) -> None:
        if result is None:
            self.last.setText("")
            return
        try:
            when = datetime.fromisoformat(result.ended).strftime("%-I:%M %p, %b %-d")
        except ValueError:
            when = result.ended
        bits = [result.outcome]
        if result.capacity:
            bits.append(f"{result.capacity:.0f} mAh")
        if result.elapsed_s:
            bits.append(format_elapsed(result.elapsed_s))
        if result.chemistry:
            bits.append(f"{chem.label(result.chemistry)} {chem.operation_label(result.operation).lower()}")
        self.last.setText(f"Last run: {' · '.join(bits)} · ended {when}")

    def _chip(self, text: str, key: str) -> None:
        self.chip.setText(text)
        self.chip.setStyleSheet(f"background: {STATUS_COLORS.get(key, '#8e8e93')};")

    def _refresh_buttons(self) -> None:
        online = self.main.online and self.reading.available
        preset = self.selected_preset()
        self.start.setEnabled(bool(online and not self.reading.active and preset and not preset.problems()))
        self.stop.setEnabled(bool(online and self.reading.active))
        if preset is not None and preset.problems():
            self.summary.setText("Fix this preset: " + " ".join(preset.problems()))

    # ----- actions -----

    def _start(self) -> None:
        preset = self.selected_preset()
        if preset is None:
            return
        if problem := self.main.cannot_start(preset):
            QMessageBox.warning(self, f"Start slot {self.slot}", problem)
            return
        answer = QMessageBox.question(
            self,
            f"Start slot {self.slot}",
            f"Start “{preset.name}” on slot {self.slot}?\n\n{preset.summary()}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.main.start_preset(self.slot, preset)

    def _stop(self) -> None:
        self.main.stop_slot(self.slot)

    def _show_curve(self) -> None:
        self.main.show_curve(self.slot)


# First wait before asking Home Assistant again what start_program accepts.
SERVICES_RETRY_S = 5

SPLIT_REST_NEEDS = ("Two different rest times need the skyrc_mc5000 integration 0.6.0 or later "
                    "in Home Assistant: update it, or make both rests the same.")


def fit_to_screen(dialog: QWidget, width: int, height: int) -> None:
    """Open at this size, or smaller when the screen has less room."""
    room = (dialog.parentWidget() or dialog).screen().availableGeometry()
    dialog.resize(min(width, room.width() - 40), min(height, room.height() - 60))


def show_value(box: QSpinBox | QDoubleSpinBox, value: float, lo: float, hi: float) -> None:
    """Limit a field to lo–hi, but still show an older preset's value outside that."""
    box.setRange(min(lo, value), max(hi, value))
    box.setValue(value)


class PresetDialog(QDialog):
    """Add, change and delete presets."""

    def __init__(self, store: PresetStore, parent: QWidget | None = None,
                 split_rest: bool = True, select: str | None = None) -> None:
        super().__init__(parent)
        self.store = store
        # Whether Home Assistant's integration takes two rest times (0.6.0+).
        self.split_rest = split_rest
        self._two_rests = False
        self._imported = False
        self.setWindowTitle("Presets")
        fit_to_screen(self, 1100, 920)
        self.items = [Preset(**asdict(p)) for p in store.presets]
        self._loading = False

        layout = QHBoxLayout(self)
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._select)
        left.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, fn in (("Add", self._add), ("Copy", self._copy), ("Delete", self._delete),
                         ("Up", self._up), ("Down", self._down)):
            btn = QPushButton(text)
            btn.clicked.connect(fn)
            row.addWidget(btn)
        left.addLayout(row)
        files = QHBoxLayout()
        for text, fn in (("Import…", self._import), ("Export…", self._export)):
            btn = QPushButton(text)
            btn.clicked.connect(fn)
            files.addWidget(btn)
        left.addLayout(files)
        layout.addLayout(left, 1)

        right = QVBoxLayout()
        form = QFormLayout()
        self.name = QLineEdit()
        self.battery = QComboBox()
        for key, label in chem.CHEMISTRIES.items():
            self.battery.addItem(label, key)
        self.operation = QComboBox()
        self.charge = QDoubleSpinBox()
        self.charge.setRange(*chem.CHARGE_A)
        self.charge.setSingleStep(0.05)
        self.charge.setSuffix(" A")
        self.discharge = QDoubleSpinBox()
        self.discharge.setRange(*chem.DISCHARGE_A)
        self.discharge.setSingleStep(0.05)
        self.discharge.setSuffix(" A")
        self.capacity = QSpinBox()
        self.capacity.setRange(*chem.CAPACITY_MAH)
        self.capacity.setSingleStep(100)
        self.capacity.setSuffix(" mAh")
        self.storage = QDoubleSpinBox()
        self.storage.setRange(2.0, 4.35)
        self.storage.setDecimals(2)
        self.storage.setSingleStep(0.05)
        self.storage.setSuffix(" V")
        self.cutoff_default = QCheckBox("Charger default")
        self.cutoff = QDoubleSpinBox()
        self.cutoff.setRange(0.5, 4.3)
        self.cutoff.setDecimals(2)
        self.cutoff.setSingleStep(0.05)
        self.cutoff.setSuffix(" V")
        cutoff_row = QHBoxLayout()
        cutoff_row.addWidget(self.cutoff)
        cutoff_row.addWidget(self.cutoff_default)
        self.cycles = QSpinBox()
        self.cycles.setRange(*chem.CYCLES)
        self.note = QLineEdit()
        form.addRow("Name", self.name)
        form.addRow("Battery type", self.battery)
        form.addRow("Mode", self.operation)
        form.addRow("Charge current", self.charge)
        form.addRow("Discharge current", self.discharge)
        form.addRow("Capacity", self.capacity)
        self.capacity_hint = QLabel("")
        self.capacity_hint.setObjectName("muted")
        self.capacity_hint.setWordWrap(True)
        form.addRow("", self.capacity_hint)
        form.addRow("Storage voltage", self.storage)
        form.addRow("Discharge cutoff", cutoff_row)
        self.cycle_mode = QComboBox()
        for key, label in chem.CYCLE_MODES.items():
            self.cycle_mode.addItem(label, key)
        form.addRow("Cycles", self.cycles)
        form.addRow("Cycle order", self.cycle_mode)
        form.addRow("Note", self.note)
        self.form = form

        # Advanced settings: hidden until asked for.
        self.show_adv = QCheckBox("Show advanced settings")
        self.adv_box = QWidget()
        adv = QFormLayout(self.adv_box)
        adv.setContentsMargins(0, 0, 0, 0)

        def spin(lo: float, hi: float, step: float, suffix: str, decimals: int = 0):
            box = QDoubleSpinBox() if decimals else QSpinBox()
            if decimals:
                box.setDecimals(decimals)
            box.setRange(lo, hi)
            box.setSingleStep(step)
            box.setSuffix(suffix)
            return box

        self.charge_v_default = QCheckBox("Full charge")
        self.charge_v = spin(1.0, 4.35, 0.01, " V", 2)
        charge_v_row = QHBoxLayout()
        charge_v_row.addWidget(self.charge_v)
        charge_v_row.addWidget(self.charge_v_default)
        self.charge_end = spin(*chem.END_MA, 10, " mA")
        self.discharge_end = spin(*chem.END_MA, 10, " mA")
        self.rest = spin(*chem.REST_MIN, 1, " min")
        self.rest_charge = spin(*chem.REST_MIN, 1, " min")
        self.rest_discharge = spin(*chem.REST_MIN, 1, " min")
        self.delta_v = spin(*chem.DELTA_MV, 1, " mV")
        self.trickle = spin(0, 300, 10, " mA")
        self.max_temp = spin(20, 71, 1, " °C")
        self.time_limit = spin(0, 1440, 30, " min")
        self.time_limit.setSpecialValueText("Charger default")
        self.restart = spin(0, 4.3, 0.01, " V", 2)
        self.restart.setSpecialValueText("Off")
        adv.addRow("Charge voltage", charge_v_row)
        adv.addRow("Charge end current", self.charge_end)
        adv.addRow("Discharge end current", self.discharge_end)
        adv.addRow("Rest between phases", self.rest)
        adv.addRow("Rest after charge", self.rest_charge)
        adv.addRow("Rest after discharge", self.rest_discharge)
        adv.addRow("−ΔV (full detection)", self.delta_v)
        adv.addRow("Trickle after charge", self.trickle)
        adv.addRow("Temperature limit", self.max_temp)
        adv.addRow("Time limit", self.time_limit)
        adv.addRow("Restart below", self.restart)
        self.adv = adv
        self.adv_box.hide()
        self.show_adv.toggled.connect(self._show_advanced)

        form_box = QWidget()
        form_layout = QVBoxLayout(form_box)
        form_layout.setContentsMargins(0, 0, 12, 0)
        form_layout.addLayout(form)
        form_layout.addWidget(self.adv_box)
        form_layout.addStretch()
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidget(form_box)
        right.addWidget(self.scroll, 1)
        right.addWidget(self.show_adv)  # below the scrolling part, so it's always in view
        self.problems = QLabel("")
        self.problems.setObjectName("error")
        self.problems.setWordWrap(True)
        right.addWidget(self.problems)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        right.addWidget(buttons)
        layout.addLayout(right, 2)

        for widget in (self.name, self.note):
            widget.textChanged.connect(self._edited)
        for widget in (self.charge, self.discharge, self.storage, self.cutoff):
            widget.valueChanged.connect(self._edited)
        self.capacity.valueChanged.connect(self._edited)
        self.cycles.valueChanged.connect(self._edited)
        self.cutoff_default.toggled.connect(self._edited)
        self.battery.currentIndexChanged.connect(self._battery_changed)
        self.operation.currentIndexChanged.connect(self._edited)
        self.cycle_mode.currentIndexChanged.connect(self._edited)
        for widget in (self.charge_v, self.charge_end, self.discharge_end, self.rest,
                       self.rest_charge, self.rest_discharge,
                       self.delta_v, self.trickle, self.max_temp, self.time_limit, self.restart):
            widget.valueChanged.connect(self._edited)
        self.charge_v_default.toggled.connect(self._edited)

        self._fill_list()
        if self.items:
            names = [p.name for p in self.items]
            self.list.setCurrentRow(names.index(select) if select in names else 0)
        else:
            self._enable_form(False)

    def set_split_rest(self, split_rest: bool) -> None:
        """Home Assistant has said what it takes while the window was open."""
        if split_rest != self.split_rest:
            self.split_rest = split_rest
            self._update_visibility()
            self._show_problems()

    def _show_advanced(self, on: bool) -> None:
        self.adv_box.setVisible(on)
        if on:  # bring the section into view once it has been laid out
            QTimer.singleShot(0, self, lambda: self.scroll.verticalScrollBar().setValue(
                self.adv_box.y() - 8))

    def _fill_list(self, keep: int | None = None) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems([p.name for p in self.items])
        self.list.blockSignals(False)
        if keep is not None and self.items:
            self.list.setCurrentRow(max(0, min(keep, len(self.items) - 1)))

    def _enable_form(self, on: bool) -> None:
        for i in range(self.form.rowCount()):
            item = self.form.itemAt(i, QFormLayout.ItemRole.FieldRole)
            if item and item.widget():
                item.widget().setEnabled(on)
        self.cutoff.setEnabled(on)
        self.cutoff_default.setEnabled(on)

    def _current(self) -> Preset | None:
        row = self.list.currentRow()
        return self.items[row] if 0 <= row < len(self.items) else None

    def _select(self, row: int) -> None:
        preset = self._current()
        self._enable_form(preset is not None)
        if preset is None:
            return
        self._loading = True
        self.name.setText(preset.name)
        self.battery.setCurrentIndex(max(0, self.battery.findData(preset.battery_type)))
        self._fill_operations(preset.battery_type, preset.operation)
        self.charge.setValue(preset.charge_current)
        self.discharge.setValue(preset.discharge_current)
        show_value(self.capacity, preset.capacity, *chem.CAPACITY_MAH)
        self.storage.setValue(
            (preset.storage_voltage or chem.STORAGE_MV.get(preset.battery_type, 3800)) / 1000
        )
        self.cutoff_default.setChecked(preset.discharge_voltage is None)
        self._show_cutoff(preset.discharge_voltage or chem.DISCHARGE_MV[preset.battery_type],
                          preset.battery_type)
        show_value(self.cycles, preset.cycle_count, *chem.CYCLES)
        self.cycle_mode.setCurrentIndex(max(0, self.cycle_mode.findData(preset.cycle_mode)))
        self.note.setText(preset.note)
        top = chem.MAX_CHARGE_MV[preset.battery_type]
        self.charge_v.setMaximum(top / 1000)
        self.charge_v_default.setChecked(preset.charge_voltage is None)
        self.charge_v.setValue((preset.charge_voltage or top) / 1000)
        show_value(self.charge_end, preset.charge_end_current, *chem.END_MA)
        show_value(self.discharge_end, preset.discharge_end_current, *chem.END_MA)
        self._show_rests(preset)
        show_value(self.delta_v, preset.delta_v, *chem.DELTA_MV)
        self.trickle.setValue(preset.trickle_current)
        self.max_temp.setValue(preset.protection_temperature)
        self.time_limit.setValue(preset.protection_time)
        self.restart.setMaximum((top - 10) / 1000)
        self.restart.setValue(preset.restart_voltage / 1000)
        self._loading = False
        self._update_visibility()
        self._show_problems()

    def _show_rests(self, preset: Preset) -> None:
        charge, discharge = preset.rests()
        show_value(self.rest, charge if charge == discharge else preset.rest_time, *chem.REST_MIN)
        show_value(self.rest_charge, charge, *chem.REST_MIN)
        show_value(self.rest_discharge, discharge, *chem.REST_MIN)

    def _show_cutoff(self, mv: int, battery: str) -> None:
        lo, hi = chem.CUTOFF_MV[battery]
        show_value(self.cutoff, mv / 1000, lo / 1000, hi / 1000)

    def _fill_operations(self, battery: str, selected: str | None) -> None:
        self.operation.blockSignals(True)
        self.operation.clear()
        for op in chem.OPERATIONS[battery]:
            self.operation.addItem(chem.operation_label(op), op)
        idx = self.operation.findData(selected)
        self.operation.setCurrentIndex(idx if idx >= 0 else 0)
        self.operation.blockSignals(False)

    def _battery_changed(self) -> None:
        if self._loading:
            return
        battery = self.battery.currentData()
        self._fill_operations(battery, self.operation.currentData())
        self.storage.setValue(chem.STORAGE_MV.get(battery, 3800) / 1000)
        self._loading = True  # the new battery's range, before anything is written back
        self._show_cutoff(chem.DISCHARGE_MV[battery], battery)
        self._loading = False
        top = chem.MAX_CHARGE_MV[battery]
        self.charge_v.setMaximum(top / 1000)
        self.charge_v_default.setChecked(True)
        self.charge_v.setValue(top / 1000)
        self.restart.setMaximum((top - 10) / 1000)
        self.restart.setValue(0)
        self._edited()

    def _wants_two_rests(self, preset: Preset | None, op: str) -> bool:
        # A preset that already has two rests keeps showing them, so they can be
        # made equal again for an older integration.
        charge, discharge = preset.rests() if preset else (0, 0)
        return op in chem.SPLIT_REST_OPERATIONS and (self.split_rest or charge != discharge)

    def _update_visibility(self) -> None:
        op = self.operation.currentData() or "charge"
        rows = {
            self.charge: chem.uses_charge(op) and chem.sets_currents(op),
            self.discharge: chem.uses_discharge(op) and chem.sets_currents(op),
            self.storage: op == "storage",
            self.cycles: op == "cycle",
        }
        rows[self.cycle_mode] = op == "cycle"
        for widget, visible in rows.items():
            self.form.setRowVisible(widget, visible)
        self.capacity_hint.setText(chem.capacity_hint(op))
        self.cutoff.setEnabled(not self.cutoff_default.isChecked())
        battery = self.battery.currentData() or "nimh"
        nickel = battery in chem.NICKEL
        preset = self._current()
        self._two_rests = self._wants_two_rests(preset, op)
        adv_rows = {
            self.charge_end: chem.uses_charge(op),
            self.discharge_end: chem.uses_discharge(op),
            self.rest: chem.uses_rest(op) and not self._two_rests,
            self.rest_charge: self._two_rests,
            self.rest_discharge: self._two_rests,
            self.delta_v: nickel and chem.uses_charge(op),
            self.trickle: nickel and chem.uses_charge(op),
            self.time_limit: True,
            self.max_temp: True,
            self.restart: battery in chem.LITHIUM and op == "charge",
        }
        for widget, visible in adv_rows.items():
            self.adv.setRowVisible(widget, visible)
        self.charge_v.setEnabled(not self.charge_v_default.isChecked())

    def _edited(self, *_: Any) -> None:
        if self._loading:
            return
        preset = self._current()
        if preset is None:
            return
        preset.name = self.name.text()
        preset.battery_type = self.battery.currentData()
        preset.operation = self.operation.currentData()
        preset.charge_current = round(self.charge.value(), 2)
        preset.discharge_current = round(self.discharge.value(), 2)
        preset.capacity = self.capacity.value()
        preset.storage_voltage = (
            round(self.storage.value() * 1000) if preset.operation == "storage" else None
        )
        preset.discharge_voltage = (
            None if self.cutoff_default.isChecked() else round(self.cutoff.value() * 1000)
        )
        preset.cycle_count = self.cycles.value() if preset.operation == "cycle" else 1
        preset.cycle_mode = self.cycle_mode.currentData() or "charge_discharge"
        preset.note = self.note.text()
        preset.charge_voltage = (
            None if self.charge_v_default.isChecked() else round(self.charge_v.value() * 1000)
        )
        preset.charge_end_current = self.charge_end.value()
        preset.discharge_end_current = self.discharge_end.value()
        # Only the fields this mode shows count; one without rests leaves them alone.
        if self._wants_two_rests(preset, preset.operation):
            preset.set_rests(self.rest_charge.value(), self.rest_discharge.value())
        elif chem.uses_rest(preset.operation):
            preset.set_rests(self.rest.value(), self.rest.value())
        self._loading = True
        self._show_rests(preset)
        self._loading = False
        preset.delta_v = self.delta_v.value()
        preset.trickle_current = self.trickle.value()
        preset.protection_temperature = self.max_temp.value()
        preset.protection_time = self.time_limit.value()
        preset.restart_voltage = (
            round(self.restart.value() * 1000)
            if preset.battery_type in chem.LITHIUM and preset.operation == "charge" else 0
        )
        item = self.list.currentItem()
        if item:
            item.setText(preset.name)
        self._update_visibility()
        self._show_problems()

    def _show_problems(self) -> None:
        preset = self._current()
        issues = preset.problems() if preset else []
        names = [p.name.strip() for p in self.items]
        if preset and names.count(preset.name.strip()) > 1:
            issues.append("Another preset already has this name.")
        if preset and preset.splits_rest and not self.split_rest:
            issues.append(SPLIT_REST_NEEDS)
        self.problems.setText(" ".join(issues))

    def _add(self) -> None:
        self.items.append(Preset("New preset", "nimh", "charge", 2000))
        self._fill_list(len(self.items) - 1)

    def _copy(self) -> None:
        preset = self._current()
        if preset is None:
            return
        clone = Preset(**asdict(preset))
        clone.name = f"{preset.name} (copy)"
        self.items.insert(self.list.currentRow() + 1, clone)
        self._fill_list(self.list.currentRow() + 1)

    def _delete(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.items):
            del self.items[row]
            self._fill_list(row)
            if not self.items:
                self._enable_form(False)

    def _up(self) -> None:
        self._move(-1)

    def _down(self) -> None:
        self._move(1)

    def _move(self, delta: int) -> None:
        row = self.list.currentRow()
        new = row + delta
        if 0 <= row < len(self.items) and 0 <= new < len(self.items):
            self.items[row], self.items[new] = self.items[new], self.items[row]
            self._fill_list(new)

    def _import(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "Import presets", documents_dir(), "Preset export (*.json);;All files (*)")
        if path:
            self.import_from(path)

    def import_from(self, path: str) -> None:
        try:
            items = read_file(path)
        except PresetFileError as err:
            QMessageBox.warning(self, "Import presets", str(err))
            return
        dialog = ImportDialog(items, self.items, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        before = len(self.items)
        self.items = dialog.result_presets()
        self._imported = True
        added = len(self.items) > before
        self._fill_list(before if added else max(0, self.list.currentRow()))
        self._select(self.list.currentRow())

    def _export(self) -> None:
        bad = [p.name for p in self.items if p.problems()]
        if bad or not self.items:
            QMessageBox.warning(self, "Export presets",
                                "Fix these presets first: " + ", ".join(bad) if bad
                                else "There are no presets to export.")
            return
        dialog = QFileDialog(self, "Export presets", documents_dir(), "Preset export (*.json)")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix("json")
        dialog.selectFile(f"mc5000-presets-{datetime.now():%Y-%m-%d}.json")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.export_to(dialog.selectedFiles()[0])

    def export_to(self, path: str) -> None:
        try:
            Path(path).write_text(export_text(self.items), encoding="utf-8")
        except OSError as err:
            QMessageBox.warning(self, "Export presets",
                                f"Couldn't write the file: {err.strerror or err}")
            return
        count = len(self.items)
        QMessageBox.information(self, "Export presets",
                                f"Saved {count} preset{'s' if count != 1 else ''} to\n{path}")

    def _save(self) -> None:
        names = [p.name.strip() for p in self.items]
        bad = [p.name for p in self.items if p.problems()]
        if len(set(names)) != len(names):
            QMessageBox.warning(self, "Presets", "Two presets have the same name.")
            return
        if bad:
            QMessageBox.warning(self, "Presets", "Fix these presets first: " + ", ".join(bad))
            return
        for p in self.items:
            p.name = p.name.strip()
        if self._imported:
            try:
                self.store.backup()
            except OSError as err:
                QMessageBox.warning(self, "Presets", "Nothing was saved: your current presets "
                                    f"couldn't be backed up ({err.strerror or err}).")
                return
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Home Assistant connection")
        self.resize(900, 360)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "The charger stays connected to Home Assistant; this app sends its "
            "commands through Home Assistant. Create a token in Home Assistant under "
            "your profile → Security → Long-lived access tokens."
        )
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        layout.addWidget(intro)
        form = QFormLayout()
        self.url = QLineEdit(settings.url)
        self.url.setPlaceholderText("http://homeassistant.local:8123")
        self.token = QLineEdit(settings.token)
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.verify = QCheckBox("Check the HTTPS certificate")
        self.verify.setChecked(settings.verify_tls)
        form.addRow("Address", self.url)
        form.addRow("Access token", self.token)
        form.addRow("", self.verify)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def value(self) -> Settings:
        return Settings(self.url.text().strip(), self.token.text().strip(), self.verify.isChecked())


SETTING_LABELS = [
    ("backlight", "Screen backlight"),
    ("screen_timeout", "Screen timeout"),
    ("keypress_beep", "Keypress beep"),
    ("notify_beep", "Alert beep (errors and completion)"),
    ("completion_tone", "Completion tone"),
]
OPTION_LABELS = {"off": "Off", "low": "Low", "medium": "Medium", "high": "High",
                 "once": "Once", "repeat": "Repeat every 30 min"}


def option_label(option: str) -> str:
    if option.endswith("_min"):
        return option.replace("_min", " min")
    return OPTION_LABELS.get(option, option.replace("_", " ").capitalize())


class ChargerSettingsDialog(QDialog):
    """The charger's own system settings, changed through Home Assistant."""

    def __init__(self, main: "MainWindow") -> None:
        super().__init__(main)
        self.main = weakref.proxy(main)
        self.setWindowTitle("Charger settings")
        self.resize(900, 640)
        layout = QVBoxLayout(self)
        intro = QLabel("These are the charger's own settings (the same as its System "
                       "Settings menu). Changes apply right away.")
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.combos: dict[str, QComboBox] = {}
        for key, label in SETTING_LABELS:
            combo = QComboBox()
            combo.setProperty("setting", key)
            combo.activated.connect(self._chosen)
            self.combos[key] = combo
            form.addRow(label, combo)
        layout.addLayout(form)
        self.note = QLabel("")
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.firmware = QLabel("")
        self.firmware.setTextFormat(Qt.TextFormat.PlainText)
        self.firmware.setWordWrap(True)
        layout.addSpacing(8)
        layout.addWidget(self.firmware)
        layout.addStretch()
        row = QHBoxLayout()
        calibration = QPushButton("Check calibration")
        calibration.clicked.connect(self._check_calibration)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        row.addWidget(calibration)
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)
        self.refresh(main.states)

    def _check_calibration(self) -> None:
        self.main.check_calibration(self)

    def _firmware_text(self, states: dict[str, Any]) -> str:
        firmware = read_firmware(self.main.charger, states)
        if firmware is None:
            return ""  # integration before 0.4.0
        if not firmware.installed:
            return "Firmware: not known until the charger has connected."
        if not firmware.newer:
            return f"Firmware {firmware.installed} installed · no newer version reported"
        lines = [f"Firmware {firmware.installed} installed · {firmware.latest} available"]
        if firmware.summary:
            lines.append(f"SkyRC's note: {firmware.summary}")
        lines.append("It installs from SkyRC's app, not from here. Turn the charger's Connection "
                     "switch off in Home Assistant first, so the SkyRC app can connect.")
        return "\n".join(lines)

    def refresh(self, states: dict[str, Any]) -> None:
        text = self._firmware_text(states)
        self.firmware.setText(text)
        self.firmware.setVisible(bool(text))
        settings = self.main.charger.settings
        if not settings:
            self.note.setText("Your Home Assistant integration doesn't have the charger "
                              "settings yet: update skyrc_mc5000 to 0.3.0 or later.")
        missing = False
        for key, combo in self.combos.items():
            state = states.get(settings.get(key, ""), {})
            options = list(state.get("attributes", {}).get("options") or [])
            current = state.get("state")
            combo.blockSignals(True)
            if [combo.itemData(i) for i in range(combo.count())] != options:
                combo.clear()
                for option in options:
                    combo.addItem(option_label(option), option)
            idx = combo.findData(current)
            combo.setCurrentIndex(idx)
            combo.setEnabled(bool(self.main.online and idx >= 0))
            combo.blockSignals(False)
            missing = missing or idx < 0
        if settings and missing:
            self.note.setText("Some settings aren't available: the charger may be off or "
                              "out of range.")
        elif settings:
            self.note.setText("")

    def _chosen(self, index: int) -> None:
        combo = self.sender()
        key = combo.property("setting")
        eid = self.main.charger.settings.get(key)
        if eid:
            self.main.client.call_service("select", "select_option",
                                          {"option": combo.itemData(index)}, entity_id=eid)


class MainWindow(QMainWindow):
    def __init__(self, client: HaClient | None = None) -> None:
        super().__init__()
        self.setWindowTitle("MC5000 Bench")
        self.resize(1600, 960)
        self.settings = load_settings()
        self.presets = PresetStore.load(config_dir() / "presets.json")
        self.selection: dict[str, str] = load_json("selection.json") or {}
        self.tracker = RunTracker()
        for slot, raw in (load_json("results.json") or {}).items():
            try:
                self.tracker.results[int(slot)] = RunResult(**raw)
            except (TypeError, ValueError):
                pass
        self.charger = ChargerEntities()
        self.states: dict[str, dict[str, Any]] = {}
        self.online = False
        # What start_program accepts; None until Home Assistant has said.
        self.start_fields: set[str] | None = None
        self._asking_services = False
        self._services_wait = SERVICES_RETRY_S
        self._services_timer = QTimer(self)
        self._services_timer.setSingleShot(True)
        self._services_timer.timeout.connect(self._ask_services)
        self.last_start: dict[int, float] = {}  # slot -> time.monotonic()

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("MC5000")
        title.setObjectName("slotTitle")
        self.dot = QLabel("●")
        self.status = ElidedLabel("Not connected")
        self.status.setObjectName("muted")
        self.usb_label = QLabel("")
        self.usb_label.setObjectName("muted")
        self.several_btn = QPushButton("Start several")
        self.several_btn.clicked.connect(self.start_several)
        charger_btn = QPushButton("Charger")
        charger_btn.clicked.connect(self.show_charger_settings)
        history_btn = QPushButton("History")
        history_btn.clicked.connect(self.show_history)
        presets_btn = QPushButton("Presets")
        presets_btn.clicked.connect(self.edit_presets)
        settings_btn = QPushButton("Settings")
        settings_btn.clicked.connect(self.edit_settings)
        self.stop_all = QPushButton("Stop all")
        self.stop_all.setObjectName("stop")
        self.stop_all.clicked.connect(self._stop_all)
        # Full screen has no title bar, so the window needs its own way out.
        # Closing only closes the app: Home Assistant keeps running the charger.
        close_btn = QPushButton("Close")
        close_btn.setToolTip("Close MC5000 Bench (charging carries on)")
        close_btn.clicked.connect(self.close)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)
        QShortcut(QKeySequence("F11"), self, activated=self._toggle_fullscreen)
        header.addWidget(title)
        header.addSpacing(12)
        header.addWidget(self.dot)
        header.addWidget(self.status, 1)
        header.addWidget(self.usb_label)
        header.addSpacing(12)
        header.addWidget(self.several_btn)
        header.addWidget(history_btn)
        header.addWidget(presets_btn)
        header.addWidget(charger_btn)
        header.addWidget(settings_btn)
        header.addWidget(self.stop_all)
        header.addSpacing(12)
        header.addWidget(close_btn)
        root.addLayout(header)

        banner_row = QHBoxLayout()
        self.banner = QLabel(
            "Home Assistant's connection to the charger is paused (for the SkyRC app)."
        )
        self.banner.setObjectName("banner")
        self.reconnect = QPushButton("Reconnect charger")
        self.reconnect.clicked.connect(self._reconnect_charger)
        banner_row.addWidget(self.banner, 1)
        banner_row.addWidget(self.reconnect)
        self.banner_box = QWidget()
        self.banner_box.setLayout(banner_row)
        self.banner_box.hide()
        root.addWidget(self.banner_box)

        grid = QGridLayout()
        grid.setSpacing(16)
        self.cards: dict[int, SlotCard] = {}
        for i, slot in enumerate(SLOTS):
            card = SlotCard(slot, self)
            self.cards[slot] = card
            grid.addWidget(card, i // 2, i % 2)
            card.show_result(self.tracker.results.get(slot))
        root.addLayout(grid, 1)
        self.setCentralWidget(central)
        self._fill_presets()
        self._set_status("connecting" if self.settings.complete else "error",
                         "Set up the Home Assistant connection under Settings."
                         if not self.settings.complete else "Connecting…")

        self.client = client or HaClient()
        self.client.status.connect(self._set_status)
        self.client.charger_found.connect(self._charger_found)
        self.client.states_changed.connect(self._states_changed)
        self.client.service_failed.connect(self._service_failed)
        self.client.response.connect(self._response)
        # Weak link back to the window (see SlotCard) so no Qt reference cycle forms.
        self.history = HistoryService(self.client, weakref.proxy(self))
        self._curve_dialogs: list[CurveDialog] = []
        self._settings_dialog: ChargerSettingsDialog | None = None
        self._several_dialog: StartSeveralDialog | None = None
        self._calibration_dialog: CalibrationDialog | None = None
        self._preset_dialog: PresetDialog | None = None
        self._swept = False
        # Keep a recent copy of each running slot's curve from the charger, and
        # fetch it once more after the run ends, so the saved run has the detail.
        self._curve_timer = QTimer(self)
        self._curve_timer.timeout.connect(self._fetch_charger_curves)
        self._curve_timer.start(120_000)
        if self.settings.complete:
            self.client.connect_to(self.settings.url, self.settings.token, self.settings.verify_tls)

    # ----- connection -----

    def _set_status(self, level: str, message: str) -> None:
        self.online = level == "ok"
        color = {"ok": "#43a047", "connecting": "#fb8c00"}.get(level, "#e53935")
        self.dot.setStyleSheet(f"color: {color};")
        self.status.setText(message)
        self.stop_all.setEnabled(self.online)
        self.several_btn.setEnabled(self.online)
        self.start_fields = None  # the integration may have been updated meanwhile
        self._asking_services = False
        self._services_wait = SERVICES_RETRY_S
        self._services_timer.stop()
        self._ask_services()
        for card in self.cards.values():
            if self.online:
                card._refresh_buttons()  # states can arrive just before "ok"
            else:
                card.show_reading(SlotReading(card.slot))

    def _charger_found(self, charger: ChargerEntities) -> None:
        self.charger = charger

    def _ask_services(self) -> None:
        """Ask what start_program accepts; the answer arrives in _response."""
        if self.online and not self._asking_services:
            self._asking_services = True
            self.client.request("services", {"type": "get_services"}, timeout=30)

    def _response(self, key: str, result: Any, _error: str) -> None:
        if key != "services":
            return
        self._asking_services = False
        if isinstance(result, dict):
            service = (result.get("skyrc_mc5000") or {}).get("start_program") or {}
            # Without the action the integration hasn't finished starting, which says
            # nothing about its version.
            self.start_fields = set(service.get("fields") or {}) or None
        if self.start_fields is None:
            if self.online:
                self._services_timer.start(int(self._services_wait * 1000))
                self._services_wait = min(self._services_wait * 2, 300)
        else:
            self._services_timer.stop()
            self._services_wait = SERVICES_RETRY_S
        if self._preset_dialog is not None:
            self._preset_dialog.set_split_rest(self.split_rest is not False)
        if self._several_dialog is not None:
            self._several_dialog.refresh()

    @property
    def split_rest(self) -> bool | None:
        """Whether the integration takes two rest times; None when not known yet."""
        if self.start_fields is None:
            return None
        return {"charge_rest_time", "discharge_rest_time"} <= self.start_fields

    def cannot_start(self, preset: Preset) -> str:
        """Why Home Assistant can't take this preset; empty when it can."""
        if not preset.splits_rest or self.split_rest:
            return ""
        if self.split_rest is None:
            return ("Still checking whether Home Assistant's integration supports two rest "
                    "times. Try again in a moment.")
        return SPLIT_REST_NEEDS

    def _states_changed(self, states: dict[str, dict[str, Any]]) -> None:
        self.states = states
        now = datetime.now().isoformat(timespec="seconds")
        changed_results = False
        for slot, card in self.cards.items():
            reading = read_slot(slot, self.charger, states)
            card.show_reading(reading)
            if self.tracker.update(reading, now):
                card.show_result(self.tracker.results[slot])
                changed_results = True
        if changed_results:
            save_json("results.json", {str(k): asdict(v) for k, v in self.tracker.results.items()})
        # Copy finished runs into the local archive: once after connecting
        # (catches runs from while the app was closed) and after each run ends.
        if not self._swept and self.charger.found:
            self._swept = True
            self.history.load_runs(days=12)
        elif changed_results:
            self.history.load_runs(days=2)
        for dialog in list(self._curve_dialogs):
            dialog.live(self.charger, states)
        if self._settings_dialog is not None:
            self._settings_dialog.refresh(states)
        if self._several_dialog is not None:
            self._several_dialog.refresh()
        if self._calibration_dialog is not None:
            self._calibration_dialog.tick()
        usb = read_usb(self.charger, states)
        if usb is not None and usb.active:
            self.usb_label.setText(
                f"USB-C {usb.power:.1f} W · {usb.voltage or 0:.2f} V · {usb.current or 0:.2f} A"
            )
        else:
            self.usb_label.setText("USB-C idle" if usb is not None else "")
        conn = states.get(self.charger.connection or "", {})
        paused = conn.get("state") == "off"
        self.banner_box.setVisible(paused)
        if self.online:
            if paused or any(c.reading.available for c in self.cards.values()):
                self.status.setText("Connected to Home Assistant")
            else:
                self.status.setText(
                    "Connected to Home Assistant · charger not reachable (off or out of range?)"
                )

    def _fetch_charger_curves(self) -> None:
        if not self.online:
            return
        was = getattr(self, "_curve_slots", set())
        now = {slot for slot, card in self.cards.items() if card.reading.active}
        # Slots still running, plus ones that finished since the last tick: the
        # charger keeps a finished run's curve until the next run starts.
        for slot in sorted(now | was):
            self.history.fetch_charger_curve(slot)
        self._curve_slots = now

    def _service_failed(self, message: str) -> None:
        QMessageBox.warning(self, "Home Assistant", message)

    # ----- actions -----

    def start_several(self) -> None:
        self._ask_services()
        dialog = StartSeveralDialog(self)
        self._several_dialog = dialog
        try:
            dialog.exec()
        finally:
            self._several_dialog = None

    def show_started(self, slot: int, name: str) -> None:
        """Put the preset a slot was started with on its card."""
        if self.presets.get(name) is not None:
            self.cards[slot].preset.setCurrentText(name)
            self.remember_selection(slot, name)

    def start_preset_checked(self, slot: int, preset: Preset) -> None:
        """Start a slot; the outcome arrives on the client's start_result signal."""
        self.client.start_program(slot, preset.service_data(slot, self.charger.config_entry_id))

    def start_preset(self, slot: int, preset: Preset) -> None:
        self.last_start[slot] = time.monotonic()
        self.client.call_service(
            "skyrc_mc5000", "start_program",
            preset.service_data(slot, self.charger.config_entry_id),
        )

    def stop_slot(self, slot: int) -> None:
        eid = self.charger.slots.get(slot, {}).get("stop")
        if eid:
            self.client.press(eid)

    def _stop_all(self) -> None:
        if not self.charger.stop_all:
            return
        answer = QMessageBox.question(
            self, "Stop all", "Stop every slot?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.client.press(self.charger.stop_all)

    def _reconnect_charger(self) -> None:
        if self.charger.connection:
            self.client.call_service("switch", "turn_on", entity_id=self.charger.connection)

    # ----- history -----

    def show_history(self) -> None:
        HistoryDialog(self.history, self).exec()

    def show_charger_settings(self) -> None:
        dialog = ChargerSettingsDialog(self)
        self._settings_dialog = dialog
        try:
            dialog.exec()
        finally:
            self._settings_dialog = None

    def check_calibration(self, parent: QWidget | None = None) -> None:
        dialog = CalibrationDialog(self, parent)
        fit_to_screen(dialog, 1400, 940)
        self._calibration_dialog = dialog
        try:
            dialog.exec()
        finally:
            self._calibration_dialog = None

    def show_curve(self, slot: int) -> None:
        dialog = CurveDialog(slot, self.history, self)
        self._curve_dialogs.append(dialog)
        try:
            dialog.exec()
        finally:
            self._curve_dialogs.remove(dialog)

    # ----- presets & settings -----

    def _fill_presets(self) -> None:
        names = self.presets.names()
        for slot, card in self.cards.items():
            card.set_presets(names, self.selection.get(str(slot)))

    def remember_selection(self, slot: int, name: str) -> None:
        self.selection[str(slot)] = name
        save_json("selection.json", self.selection)

    def edit_presets(self, _checked: bool = False, select: str | None = None,
                     parent: QWidget | None = None) -> str | None:
        """Open the editor; returns the preset it was left on, or None when cancelled."""
        self._ask_services()
        dialog = PresetDialog(self.presets, parent or self,
                              split_rest=self.split_rest is not False, select=select)
        self._preset_dialog = dialog
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self._preset_dialog = None
        if not accepted:
            return None
        self.presets.presets = dialog.items
        self.presets.save()
        self._fill_presets()
        current = dialog._current()
        return current.name if current else ""

    def edit_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.settings = dialog.value()
            save_settings(self.settings)
            if self.settings.complete:
                self.client.connect_to(self.settings.url, self.settings.token, self.settings.verify_tls)

    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def closeEvent(self, event: Any) -> None:  # noqa: N802 - Qt name
        self.client.shutdown()
        super().closeEvent(event)


DESKTOP_ENTRY = """[Desktop Entry]
Type=Application
Name=MC5000 Bench
Comment=Control the SkyRC MC5000 charger through Home Assistant
Exec={exe}
Icon=battery
Terminal=false
Categories=Utility;Electronics;
"""


def install_desktop_entry() -> Path:
    target = Path.home() / ".local/share/applications/mc5000-bench.desktop"
    target.parent.mkdir(parents=True, exist_ok=True)
    exe = Path(sys.argv[0]).resolve()
    target.write_text(DESKTOP_ENTRY.format(exe=exe))
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mc5000-bench", description=__doc__)
    parser.add_argument("--fullscreen", action="store_true", help="fill the screen")
    parser.add_argument("--install-desktop", action="store_true",
                        help="add MC5000 Bench to the desktop's app menu and exit")
    parser.add_argument("--version", action="version", version=__version__)
    args, qt_args = parser.parse_known_args(argv)
    if args.install_desktop:
        print(f"Added {install_desktop_entry()}")
        return 0
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("mc5000-bench")
    app.setApplicationDisplayName("MC5000 Bench")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setWindowIcon(QIcon.fromTheme("battery"))
    font = QFont(app.font())
    app.setFont(font)
    window = MainWindow()
    if args.fullscreen:
        window.showFullScreen()
    else:
        window.show()
    if not window.settings.complete:
        window.edit_settings()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
