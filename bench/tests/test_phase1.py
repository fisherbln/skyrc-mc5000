"""Starting several slots, separate rest times, firmware status, preset files."""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from mc5000_bench import app as appmod
from mc5000_bench import preset_files as pf
from mc5000_bench import start_several
from mc5000_bench.charger import find_charger, read_firmware
from mc5000_bench.config import Settings, save_settings
from mc5000_bench.ha import REFUSED, STARTED, UNSURE, start_outcome
from mc5000_bench.import_ui import ImportDialog
from mc5000_bench.presets import DEFAULT_PRESETS, Preset, PresetStore

from fakeha import FIRMWARE, TOKEN, FakeHA, registry

STATUS = "sensor.skyrc_mc5000_4036_slot_{}_status"
CYCLE = dict(name="Cycle", battery_type="nimh", operation="cycle", capacity=2000)


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))


def wait_for(qapp, cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def connect(qapp, ha):
    save_settings(Settings(ha.url, TOKEN))
    window = appmod.MainWindow()
    assert wait_for(qapp, lambda: window.online and window.start_fields is not None
                    and window.cards[1].reading.available)
    return window


def starts(ha):
    return [c["service_data"] for c in ha.calls if c.get("service") == "start_program"]


# ----- several slots -----


def test_start_several_slots(qapp, monkeypatch):
    ha = FakeHA()
    window = connect(qapp, ha)
    dialog = start_several.StartSeveralDialog(window)
    window._several_dialog = dialog
    # Nothing is ticked to begin with, and the running slot can't be.
    assert dialog.ticked() == [] and not dialog.start.isEnabled()
    assert [s for s, t in dialog.tiles.items() if t.isEnabled()] == [2, 3, 4]
    assert "Charging" in dialog.tiles[1].text()
    assert "looks empty" in dialog.tiles[4].text() and "looks empty" not in dialog.tiles[3].text()

    dialog.preset.setCurrentText("NiMH charge")
    for slot in (2, 3, 4):
        dialog.tiles[slot].setChecked(True)
    assert dialog.start.text() == "Start 3 slots" and dialog.start.isEnabled()

    # The confirmation defaults to Cancel, and cancelling sends nothing.
    asked = {}

    def answer(button):
        def run(box):
            asked.update(text=box.text(), default=box.standardButton(box.defaultButton()))
            return button
        return run

    monkeypatch.setattr(QMessageBox, "exec", answer(QMessageBox.StandardButton.Cancel))
    dialog._start()
    assert asked["default"] == QMessageBox.StandardButton.Cancel
    for line in ("Slot 2: NiMH, charge at 0.5\u00a0A", "Slot 3:", "Slot 4:", "looks empty",
                 "can't tell battery types apart", "must match this preset"):
        assert line in asked["text"]
    assert starts(ha) == [] and dialog.ticked() == [2, 3, 4]

    # Slot 3 is turned down; the others still start, each with its own call.
    ha.start_errors["3"] = {"code": "service_validation_error",
                            "message": "Invalid MC5000 program: nope"}
    monkeypatch.setattr(QMessageBox, "exec", answer(QMessageBox.StandardButton.Yes))
    dialog._start()
    assert wait_for(qapp, lambda: not dialog.busy)
    assert [d["slot"] for d in starts(ha)] == ["2", "3", "4"]
    assert {s: o for s, (o, _m) in dialog.outcomes.items()} == {2: STARTED, 3: REFUSED, 4: STARTED}
    assert "Not started" in dialog.tiles[3].text() and "Started" in dialog.tiles[2].text()
    assert dialog.report.text() == "Slot 3 not started: Invalid MC5000 program: nope"
    # Started slots can't be started again while the charger settles; slot 3 can.
    assert dialog.ticked() == []
    assert [s for s, t in dialog.tiles.items() if t.isEnabled()] == [3]
    window._several_dialog = None
    dialog.done(0)
    window.close()


def test_no_reply_counts_as_unsure(qapp):
    ha = FakeHA()
    window = connect(qapp, ha)
    ha.start_errors["2"] = {"code": "home_assistant_error", "message":
                            "MC5000 command failed: MC5000 rejected or did not acknowledge the program"}
    ha.start_errors["3"] = None  # never answers
    original = window.client.start_program
    window.client.start_program = lambda slot, data: original(slot, data, timeout=0.3)
    dialog = start_several.StartSeveralDialog(window)
    dialog.send(window.presets.get("NiMH charge"), [2, 3, 4])
    assert not dialog.start.isEnabled()
    assert wait_for(qapp, lambda: not dialog.busy)
    assert [dialog.outcomes[s][0] for s in (2, 3, 4)] == [UNSURE, UNSURE, STARTED]
    assert "check the charger" in dialog.tiles[2].text()
    assert "Just started" not in dialog.tiles[2].text()
    assert "did not acknowledge" in dialog.report.text() and "Slot 3" in dialog.report.text()
    # A long message must not stretch the dialog past the screen.
    assert dialog.minimumSizeHint().width() < 1200
    # It may be running, so it isn't offered again right away, and nothing is retried.
    assert not dialog.tiles[2].isEnabled()
    assert len(starts(ha)) == 3
    dialog.done(0)
    window.close()


def test_slot_that_started_meanwhile_is_left_alone(qapp):
    ha = FakeHA()
    window = connect(qapp, ha)
    dialog = start_several.StartSeveralDialog(window)
    dialog.tiles[3].setChecked(True)
    ha.push({STATUS.format(3): "charging"})
    assert wait_for(qapp, lambda: window.cards[3].reading.active)
    dialog.send(window.presets.get("NiMH charge"), [3, 4])
    assert wait_for(qapp, lambda: not dialog.busy)
    assert [d["slot"] for d in starts(ha)] == ["4"]
    assert dialog.outcomes[3][0] == REFUSED and "charging" in dialog.outcomes[3][1]
    dialog.done(0)
    window.close()


def test_stop_before_the_rest(qapp):
    ha = FakeHA()
    window = connect(qapp, ha)
    dialog = start_several.StartSeveralDialog(window)
    dialog.send(window.presets.get("NiMH charge"), [2, 3, 4])
    assert dialog.close_btn.text() == "Don't start the rest"
    dialog.reject()  # also what Esc does
    assert wait_for(qapp, lambda: not dialog.busy)
    assert [d["slot"] for d in starts(ha)] == ["2"]
    assert dialog.outcomes[2][0] == STARTED and dialog.outcomes[4][0] == REFUSED
    dialog.done(0)
    window.close()


def test_start_outcome():
    def failed(code, message):
        return start_outcome({"success": False, "error": {"code": code, "message": message}})[0]

    assert start_outcome({"success": True}) == (STARTED, "")
    assert failed("invalid_format", "extra keys not allowed") == REFUSED
    assert failed("home_assistant_error", "The MC5000 connection is released for the SkyRC app; "
                  "turn the Connection switch back on first") == REFUSED
    assert failed("home_assistant_error", "Could not connect to MC5000 X") == REFUSED
    assert failed("home_assistant_error", "MC5000 command failed: timeout") == UNSURE
    assert failed("unknown_error", "") == UNSURE


# ----- rest times -----


def test_rest_times_in_service_data():
    # Old presets, and presets with one rest, send exactly what they did before.
    old = Preset.from_dict({**CYCLE, "rest_time": 25})
    assert old.rests() == (25, 25) and not old.splits_rest
    data = old.service_data(1)
    assert data["rest_time"] == 25 and "charge_rest_time" not in data

    p = Preset(**CYCLE)
    p.set_rests(30, 5)
    assert p.splits_rest and p.problems() == []
    data = p.service_data(1)
    assert (data["charge_rest_time"], data["discharge_rest_time"]) == (30, 5)
    p.set_rests(20, 20)
    data = p.service_data(1)
    assert data["rest_time"] == 20 and "discharge_rest_time" not in data
    # A mode without two phases never sends them.
    charge = Preset("x", "nimh", "charge", 2000, charge_rest_time=5, discharge_rest_time=9)
    assert "charge_rest_time" not in charge.service_data(1)
    assert Preset(**CYCLE, discharge_rest_time=300).problems()


def test_rest_fields_in_the_editor(qapp, tmp_path):
    dialog = appmod.PresetDialog(PresetStore.load(tmp_path / "p.json"))
    shown = dialog.adv.isRowVisible
    dialog.list.setCurrentRow(4)  # NiMH capacity test, a cycle
    p = dialog.items[4]
    assert shown(dialog.rest_charge) and shown(dialog.rest_discharge) and not shown(dialog.rest)
    dialog.rest_charge.setValue(30)
    assert p.rests() == (30, 10)
    # Passing through a mode without rests keeps both.
    dialog.operation.setCurrentIndex(dialog.operation.findData("charge"))
    assert not shown(dialog.rest) and not shown(dialog.rest_charge)
    dialog.operation.setCurrentIndex(dialog.operation.findData("cycle"))
    assert p.rests() == (30, 10)
    dialog.list.setCurrentRow(3)  # Li-ion storage: one rest
    assert shown(dialog.rest) and not shown(dialog.rest_charge)
    dialog.rest.setValue(15)
    assert dialog.items[3].rests() == (15, 15)


def test_older_integration(qapp, tmp_path, monkeypatch):
    ha = FakeHA(old=True)
    window = connect(qapp, ha)
    assert window.split_rest is False
    # The editor offers one rest, unless a preset already has two.
    dialog = appmod.PresetDialog(window.presets, window, split_rest=False)
    dialog.list.setCurrentRow(4)
    assert dialog.adv.isRowVisible(dialog.rest) and not dialog.adv.isRowVisible(dialog.rest_charge)
    dialog.rest.setValue(45)
    assert dialog.items[4].service_data(1)["rest_time"] == 45
    dialog.done(0)
    # Every built-in preset still starts.
    for preset in DEFAULT_PRESETS:
        window.start_preset(4, preset)
    assert wait_for(qapp, lambda: len(starts(ha)) == len(DEFAULT_PRESETS))
    assert all(set(d) <= ha.start_fields for d in starts(ha))
    # One that needs two rests is stopped here, with the reason.
    split = Preset(**CYCLE)
    split.set_rests(30, 5)
    window.presets.presets.append(split)
    window._fill_presets()
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[-1]))
    window.cards[4].preset.setCurrentText("Cycle")
    window.cards[4]._start()
    assert "0.6.0" in warned[0]
    several = start_several.StartSeveralDialog(window)
    several.preset.setCurrentText("Cycle")
    several.tiles[4].setEnabled(True)
    several.tiles[4].setChecked(True)
    assert not several.start.isEnabled() and "0.6.0" in several.blocked.text()
    several.done(0)
    # No firmware entity: no firmware line.
    charger = appmod.ChargerSettingsDialog(window)
    assert charger.firmware.isHidden()
    charger.done(0)
    window.close()


# ----- firmware -----


def test_firmware_status(qapp):
    ha = FakeHA()
    window = connect(qapp, ha)
    assert window.charger.firmware == FIRMWARE and FIRMWARE in window.charger.all_ids()
    dialog = appmod.ChargerSettingsDialog(window)
    window._settings_dialog = dialog
    assert "2.02 installed" in dialog.firmware.text()
    assert "no newer version reported" in dialog.firmware.text()
    # The entity stays "off" here, as it does after skipping the update in HA.
    ha.push_attributes(FIRMWARE, {"latest_version": "2.03", "release_summary": "Fixes NiZn"})
    assert wait_for(qapp, lambda: "2.03 available" in dialog.firmware.text())
    for words in ("Fixes NiZn", "SkyRC's app", "Connection switch off"):
        assert words in dialog.firmware.text()
    window._settings_dialog = None
    dialog.done(0)
    window.close()
    assert read_firmware(find_charger(registry(firmware=False)), {}) is None
    assert not read_firmware(find_charger(registry()), {}).newer


# ----- preset files -----


def envelope(*presets, **extra):
    return json.dumps({"format": pf.FORMAT, "version": 1, "presets": list(presets), **extra})


def test_export_and_import_again():
    split = Preset(**CYCLE, note="grün ☀")
    split.set_rests(30, 5)
    presets = [*DEFAULT_PRESETS, split]
    items = pf.read_text(pf.export_text(presets))
    assert [i.preset for i in items] == presets
    assert not any(i.problems or i.ignored for i in items)


@pytest.mark.parametrize("text", [
    "", "not json", "[]", "{}", '{"presets": []}', envelope(), envelope(CYCLE, version=2),
    envelope(CYCLE, version="1"), envelope(CYCLE, version=True), envelope(CYCLE, version=0),
    envelope(CYCLE, format="other"), "[" * 100_000,
])
def test_files_that_are_refused(text):
    with pytest.raises(pf.PresetFileError):
        pf.read_text(text)


@pytest.mark.parametrize("change", [
    {"capacity": "2000"}, {"capacity": None}, {"capacity": 2000.5}, {"capacity": True},
    {"charge_current": None}, {"charge_current": float("nan")}, {"charge_current": 1e400},
    {"capacity": 10 ** 400}, {"name": 5}, {"name": "  "}, {"battery_type": []},
    {"battery_type": "lead"}, {"operation": "storage"}, {"charge_current": 9}, {"note": {}},
    {"charge_rest_time": 999}, {"charge_voltage": 1700}, {"name": "x" * 500},
])
def test_bad_values_are_reported_not_imported(change):
    (item, good) = pf.read_text(envelope({**CYCLE, **change}, CYCLE))
    assert item.preset is None and item.problems
    assert good.preset is not None  # one bad preset doesn't spoil the rest


def test_import_details():
    items = pf.read_text(envelope({k: v for k, v in CYCLE.items() if k != "capacity"}, 7,
                                  {**CYCLE, "capacity": 2000.0, "future": 1}))
    assert "Capacity is missing." in items[0].problems
    assert items[1].name == "Preset 2" and items[1].preset is None
    assert items[2].preset.capacity == 2000 and items[2].ignored == ["future"]


def test_name_clashes():
    mine = [Preset(**CYCLE), Preset("Other", "liion", "charge", 3000)]
    changed, same, new, twice = pf.read_text(envelope(
        {**CYCLE, "capacity": 900}, CYCLE, {**CYCLE, "name": "New"}, {**CYCLE, "name": "New",
                                                                     "capacity": 700}))
    assert pf.choices(changed, mine, [])[0] == pf.KEEP_BOTH
    assert pf.choices(same, mine, [])[0] == pf.SKIP
    assert pf.choices(new, mine, []) == [pf.ADD, pf.SKIP]
    assert pf.choices(twice, mine, [new])[0] == pf.KEEP_BOTH

    before = [asdict(p) for p in mine]
    both = pf.merge(mine, [(changed, pf.KEEP_BOTH), (new, pf.ADD), (twice, pf.KEEP_BOTH)])
    assert [p.name for p in both] == ["Cycle", "Other", "Cycle (2)", "New", "New (2)"]
    replaced = pf.merge(mine, [(changed, pf.REPLACE), (new, pf.SKIP)])
    assert [(p.name, p.capacity) for p in replaced] == [("Cycle", 900), ("Other", 3000)]
    assert [asdict(p) for p in mine] == before


def test_import_dialog_and_backup(qapp, tmp_path, monkeypatch):
    store = PresetStore.load(tmp_path / "presets.json")
    original = store.path.read_text()
    file = tmp_path / "in.json"
    file.write_text(envelope({**CYCLE, "name": "Eneloop charge"}, {**CYCLE, "name": "Fresh"},
                             {**CYCLE, "capacity": "x"}))
    dialog = appmod.PresetDialog(store)

    # Cancelling the preview changes nothing.
    monkeypatch.setattr(ImportDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    dialog.import_from(str(file))
    assert len(dialog.items) == len(DEFAULT_PRESETS)

    def accept(preview):
        assert [c.currentData() if c else None for c in preview.combos] == ["both", "add", None]
        assert preview.ok.text() == "Import 2 presets"
        preview.combos[0].setCurrentIndex(preview.combos[0].findData("replace"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ImportDialog, "exec", accept)
    dialog.import_from(str(file))
    assert dialog.items[0].operation == "cycle" and dialog.items[-1].name == "Fresh"
    assert dialog.name.text() == "Fresh"  # the first new one is shown
    # Still nothing on disk until Save, which backs up first.
    assert store.path.read_text() == original
    assert not list(tmp_path.glob("presets-backup-*"))
    dialog._save()
    (backup,) = tmp_path.glob("presets-backup-*.json")
    assert backup.read_text() == original
    assert store.backup() != backup  # a second one in the same second gets its own name

    # If the backup can't be made, nothing is saved.
    dialog.setResult(0)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[-1]))

    def full():
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(store, "backup", full)
    dialog._save()
    assert "No space left" in warned[0] and dialog.result() == 0


def test_import_a_bad_file_and_export(qapp, tmp_path, monkeypatch):
    dialog = appmod.PresetDialog(PresetStore.load(tmp_path / "p.json"))
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: said.append(a[-1]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: said.append(a[-1]))
    (tmp_path / "bin").write_bytes(b"\xff\xfe\x00")
    dialog.import_from(str(tmp_path / "bin"))
    dialog.import_from(str(tmp_path / "missing.json"))
    (tmp_path / "big").write_bytes(b" " * (pf.MAX_BYTES + 1))
    dialog.import_from(str(tmp_path / "big"))
    assert len(said) == 3 and len(dialog.items) == len(DEFAULT_PRESETS)
    out = tmp_path / "out.json"
    dialog.export_to(str(out))
    assert [i.preset for i in pf.read_file(str(out))] == dialog.items
    dialog.export_to(str(tmp_path / "no" / "such.json"))
    assert "Couldn't write" in said[-1]
