"""Saving a run as CSV."""
from __future__ import annotations

import csv
import io
from datetime import datetime

from PySide6.QtCore import QDir, QStandardPaths

from .chart import SERIES
from .history import Run

# Plain ASCII, so any spreadsheet reads the headers whatever encoding it assumes.
UNITS = {"voltage": "V", "current": "A", "capacity": "mAh", "temperature": "C"}


def documents_dir() -> str:
    return (QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
            or QDir.homePath())


def csv_name(run: Run) -> str:
    what = "-".join(p for p in (run.chemistry, run.operation) if p) or "run"
    return f"mc5000-{datetime.fromtimestamp(run.start):%Y-%m-%d-%H%M}-slot{run.slot}-{what}.csv"


def run_csv(run: Run) -> str:
    """One row per moment something was recorded.

    Home Assistant only records changes, so a value holds until its next one; a cell is
    empty until its first.
    """
    keys = [s.key for s in SERIES if run.curve.get(s.key)]
    titles = {s.key: s.title for s in SERIES}
    readings: dict[float, dict[str, float]] = {}
    for key in keys:
        for t, value in run.curve[key]:
            readings.setdefault(t, {})[key] = value
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Elapsed (s)", "Time", *(f"{titles[k]} ({UNITS[k]})" for k in keys)])
    held: dict[str, float] = {}
    for t in sorted(readings):
        held.update(readings[t])
        writer.writerow([f"{t - run.start:.1f}",
                         datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds"),
                         *(f"{held[k]:g}" if k in held else "" for k in keys)])
    return out.getvalue()
