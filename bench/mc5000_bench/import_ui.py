"""Preview of an imported preset file, with a choice for every preset."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .preset_files import ADD, KEEP_BOTH, REPLACE, SKIP, ImportItem, choices, merge
from .presets import Preset

CHOICE_LABELS = {ADD: "Add", KEEP_BOTH: "Keep both", REPLACE: "Replace mine", SKIP: "Skip"}


class ImportDialog(QDialog):
    def __init__(self, items: list[ImportItem], existing: list[Preset],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.items = items
        self.existing = existing
        self.setWindowTitle("Import presets")
        self.resize(1300, 760)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        intro = QLabel("Check each preset before you use it. Nothing is saved until you press "
                       "Save in the preset list; your current presets are backed up then.")
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        root.addWidget(intro)

        self.table = QTableWidget(len(items), 3)
        self.table.setHorizontalHeaderLabels(["Preset", "Settings", "What to do"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 330)
        self.table.setColumnWidth(2, 230)
        self.combos: list[QComboBox | None] = []
        for row, item in enumerate(items):
            self.table.setItem(row, 0, QTableWidgetItem(item.name))
            options = choices(item, existing, items[:row])
            self.table.setItem(row, 1, QTableWidgetItem(self._details(item, options)))
            if item.preset is None:
                self.table.setItem(row, 2, QTableWidgetItem("Can't import"))
                self.combos.append(None)
                continue
            combo = QComboBox()
            for option in options:
                combo.addItem(CHOICE_LABELS[option], option)
            combo.currentIndexChanged.connect(self._update)
            self.table.setCellWidget(row, 2, combo)
            self.combos.append(combo)
        root.addWidget(self.table, 1)

        row_box = QHBoxLayout()
        self.ok = QPushButton("Import")
        self.ok.setObjectName("start")
        self.ok.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        row_box.addStretch()
        row_box.addWidget(self.ok)
        row_box.addWidget(cancel)
        root.addLayout(row_box)
        self._update()

    @staticmethod
    def _details(item: ImportItem, options: list[str]) -> str:
        if item.preset is None:
            return " ".join(item.problems)
        lines = [item.preset.summary()]
        if item.preset.splits_rest:
            charge, discharge = item.preset.rests()
            lines.append(f"Rests {charge} min after charging, {discharge} min after discharging")
        if options[0] == SKIP:
            lines.append("You already have this preset, with the same settings.")
        elif options[0] == KEEP_BOTH:
            lines.append("You already have a preset with this name.")
        if item.ignored:
            lines.append("Not used by this version: " + ", ".join(item.ignored))
        return "\n".join(lines)

    def picked(self) -> list[tuple[ImportItem, str]]:
        return [(item, combo.currentData() if combo else SKIP)
                for item, combo in zip(self.items, self.combos)]

    def result_presets(self) -> list[Preset]:
        return merge(self.existing, self.picked())

    def _update(self, *_: object) -> None:
        count = sum(choice != SKIP for _item, choice in self.picked())
        self.ok.setText(f"Import {count} preset{'s' if count != 1 else ''}" if count else "Import")
        self.ok.setEnabled(bool(count))

    def showEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().showEvent(event)
        self._fit_rows()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().resizeEvent(event)
        self._fit_rows()

    def _fit_rows(self) -> None:
        self.table.resizeRowsToContents()
        for row in range(self.table.rowCount()):
            self.table.setRowHeight(row, max(64, self.table.rowHeight(row) + 12))
