"""Comparing runs and exporting one."""
from __future__ import annotations

import csv
import io

from PySide6.QtWidgets import QMessageBox

from mc5000_bench import compare_ui
from mc5000_bench.charger import ChargerEntities
from mc5000_bench.compare_ui import CompareChart, CompareDialog, Line
from mc5000_bench.export import csv_name, run_csv
from mc5000_bench.history import Run
from mc5000_bench.history_ui import HistoryDialog

from fakeha import FakeHA
from test_phase1 import _dirs, connect, qapp, wait_for  # noqa: F401 - fixtures


def run(slot, start, seconds, volts, **extra):
    return Run(slot, start, start + seconds, "nimh", "charge", "Done", 800, seconds, curve={
        "voltage": [(start - 2, volts), (start + seconds / 2, volts + 0.1)],
        "current": [(start, -0.5)], "capacity": [], "temperature": []}, **extra)


def test_runs_line_up_at_their_start(qapp):
    chart = CompareChart()
    chart.set_lines([Line.of(0, run(1, 1000, 600, 1.3)), Line.of(1, run(2, 90000, 1200, 1.4))])
    assert chart.span == 1200
    assert [s.key for s in chart.panes()] == ["voltage", "current"]
    assert chart.values_at("voltage", 0) == [("A", 1.3), ("B", 1.4)]
    assert chart.values_at("voltage", 700) == [("A", None), ("B", 1.5)]  # A has ended
    assert chart.values_at("current", 10) == [("A", 0.5), ("B", 0.5)]


def test_every_run_has_its_own_dash_pattern():
    assert len(compare_ui.LETTERS) == len(compare_ui.DASHES) == compare_ui.MAX_RUNS
    assert len({tuple(d) for d in compare_ui.DASHES}) == compare_ui.MAX_RUNS
    assert len(set(compare_ui.LIGHT)) == len(set(compare_ui.DARK)) == compare_ui.MAX_RUNS


def test_tick_and_compare_from_history(qapp):
    ha = FakeHA()
    window = connect(qapp, ha)
    dialog = HistoryDialog(window.history, window)
    assert not dialog.compare.isEnabled()
    assert wait_for(qapp, lambda: dialog.table.rowCount() == 3)
    column = dialog.COMPARE
    dialog._cell_clicked(1, 0)  # other columns only select the run
    assert dialog.ticked == []
    dialog._cell_clicked(1, column)
    assert not dialog.compare.isEnabled()
    dialog._cell_clicked(2, column)
    assert dialog.compare.isEnabled() and dialog.compare.text() == "Compare 2 runs"
    # Ticks survive filtering and a refresh.
    dialog.filter.setCurrentIndex(3)
    assert len(dialog.ticked) == 2
    dialog.filter.setCurrentIndex(0)
    dialog.reload()
    assert wait_for(qapp, lambda: dialog.note.text() == "3 runs")
    assert dialog.compare.text() == "Compare 2 runs"

    picked = [r for r in dialog.runs if r.run_id in dialog.ticked]
    compare = CompareDialog(window.history, picked, dialog)
    assert wait_for(qapp, lambda: len(compare.chart.lines) == 2)
    assert [r.slot for r in compare.runs] == [2, 3]  # oldest first, so A is the older one
    compare.resize(1400, 900)
    compare.show()
    compare.chart._set_cursor(700)
    assert not compare.grab().isNull()
    compare.done(0)
    dialog._cell_clicked(1, column)
    assert not dialog.compare.isEnabled()
    dialog.done(0)
    window.close()


def test_no_more_than_four(qapp):
    ha = FakeHA()
    window = connect(qapp, ha)
    dialog = HistoryDialog(window.history, window)
    assert wait_for(qapp, lambda: dialog.table.rowCount() == 3)
    dialog._runs([run(1, 1000 * i, 600, 1.3) for i in range(1, 7)], "")
    for row in range(6):
        dialog._cell_clicked(row, dialog.COMPARE)
    assert len(dialog.ticked) == 4 and "up to 4" in dialog.note.text()
    dialog._cell_clicked(0, dialog.COMPARE)
    dialog._cell_clicked(5, dialog.COMPARE)
    assert len(dialog.ticked) == 4 and dialog.note.text() == "6 runs"
    dialog.done(0)
    window.close()


def test_a_run_without_readings_does_not_keep_loading(qapp):
    ha = FakeHA()
    window = connect(qapp, ha)
    window.charger = ChargerEntities()  # not connected, and these were never saved
    bare = [Run(1, 1000.0, 2000.0), Run(2, 5000.0, 6000.0)]
    dialog = CompareDialog(window.history, bare, window)
    assert {n.text() for n in dialog.notes.values()} == {"No readings saved"}
    assert "No readings" in dialog.chart.empty_text and dialog.chart.panes() == []
    dialog.done(0)
    window.close()


def test_four_runs_that_end_together_still_draw(qapp):
    chart = CompareChart()
    chart.resize(1000, 700)
    chart.set_lines([Line.of(i, run(i + 1, 1000, 600, 1.3)) for i in range(4)])
    assert not chart.grab().isNull()
    assert chart.values_at("voltage", 0) == [(x, 1.3) for x in "ABCD"]


def test_csv():
    r = run(3, 1000, 600, 1.3)
    rows = list(csv.reader(io.StringIO(run_csv(r))))
    assert rows[0] == ["Elapsed (s)", "Time", "Voltage (V)", "Current (A)"]  # nothing empty
    assert [row[0] for row in rows[1:]] == ["-2.0", "0.0", "300.0"]
    assert [row[2:] for row in rows[1:]] == [["1.3", ""], ["1.3", "-0.5"], ["1.4", "-0.5"]]
    assert rows[1][1].startswith("1970-01-01T") or rows[1][1].startswith("1969-12-31T")
    assert csv_name(r).endswith("-slot3-nimh-charge.csv")


def test_export_from_history(qapp, monkeypatch, tmp_path):
    ha = FakeHA()
    window = connect(qapp, ha)
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: said.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: said.append(a[2]))
    dialog = HistoryDialog(window.history, window)
    assert not dialog.export.isEnabled()
    assert wait_for(qapp, lambda: dialog.table.rowCount() == 3)
    dialog.table.selectRow(2)
    assert wait_for(qapp, lambda: dialog.export.isEnabled() and dialog.view.run.slot == 2)
    target = tmp_path / "run.csv"
    dialog.export_to(dialog.view.run, str(target))
    lines = target.read_text().splitlines()
    assert lines[0] == "Elapsed (s),Time,Voltage (V),Current (A),Capacity (mAh)"
    assert len(lines) > 100 and "Saved to" in said[-1]
    dialog.export_to(dialog.view.run, str(tmp_path / "missing" / "run.csv"))
    assert "Couldn't write" in said[-1]
    dialog.done(0)
    window.close()
