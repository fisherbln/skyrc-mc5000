"""0.6.1: the charger's limits, changing numbers in Start several, feature check."""
from __future__ import annotations

import json
from dataclasses import asdict

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

from mc5000_bench import app as appmod
from mc5000_bench import chemistry as chem
from mc5000_bench import start_several
from mc5000_bench.config import Settings, config_dir, save_settings
from mc5000_bench.presets import DEFAULT_PRESETS, Preset, PresetStore
from mc5000_bench.start_several import SaveChangesDialog, StartSeveralDialog, suggest_name

from fakeha import TOKEN, FakeHA
from test_phase1 import _dirs, connect, qapp, starts, wait_for  # noqa: F401 - fixtures

CYCLE = dict(name="Cycle", battery_type="nimh", operation="cycle", capacity=2000)
CHARGE = {**CYCLE, "operation": "charge"}


# ----- the charger's limits -----


@pytest.mark.parametrize("extra, words", [
    ({"capacity": 20000}, "Capacity must be 100–10000"),
    ({"discharge_voltage": 1250}, "0.60–1.00 V for NiMH"),
    ({"rest_time": 0}, "Rest time must be 1–120"),
    ({"charge_rest_time": 5, "discharge_rest_time": 240}, "Rest time must be 1–120"),
    ({"cycle_count": 4}, "Cycles must be 1–3"),
    ({"charge_end_current": 1000}, "Charge end current must be 10–990"),
    ({"delta_v": 2}, "ΔV must be 3–12"),
    ({"trickle_current": 20}, "Trickle current must be 50–300 mA, or 0 for off"),
    ({"protection_time": 10}, "Time limit must be 30–1440 min, or 0"),
])
def test_limits(extra, words):
    assert Preset(**CYCLE).problems() == []
    problems = Preset(**{**CYCLE, **extra}).problems()
    assert len(problems) == 1 and words in problems[0]


def test_limits_only_count_where_they_are_used():
    # Left over from another mode, or from an older version: still usable.
    for extra in ({"discharge_voltage": 1250}, {"rest_time": 0}, {"cycle_count": 50},
                  {"discharge_end_current": 1000}):
        assert Preset(**{**CHARGE, **extra}).problems() == []
    li = Preset("x", "liion", "discharge", 3000, delta_v=0, trickle_current=10)
    assert li.problems() == []
    # What the integration would refuse in any mode is still caught.
    assert Preset(**{**CHARGE, "rest_time": 1000}).problems()
    assert Preset(**{**CHARGE, "trickle_current": 55}).problems()


def test_every_chemistry_has_a_cutoff_range_with_its_default():
    assert set(chem.CUTOFF_MV) == set(chem.CHEMISTRIES)
    for battery, (lo, hi) in chem.CUTOFF_MV.items():
        assert lo <= chem.DISCHARGE_MV[battery] <= hi < chem.MAX_CHARGE_MV[battery]
        for op in chem.OPERATIONS[battery]:
            assert Preset("x", battery, op, 2000).problems() == []
    assert all(p.problems() == [] for p in DEFAULT_PRESETS)


def test_old_preset_loads_unchanged_and_shows_its_own_values(qapp, tmp_path):
    path = tmp_path / "presets.json"
    raw = {**CYCLE, "capacity": 20000, "discharge_voltage": 1250, "cycle_count": 9}
    path.write_text(json.dumps({"presets": [raw]}))
    store = PresetStore.load(path)
    assert {k: v for k, v in asdict(store.presets[0]).items() if k in raw} == raw
    dialog = appmod.PresetDialog(store)
    # The real numbers show, not ones quietly moved inside the limits.
    assert (dialog.capacity.value(), dialog.cycles.value()) == (20000, 9)
    assert dialog.cutoff.value() == 1.25
    assert asdict(dialog.items[0]) == asdict(store.presets[0])
    for words in ("Capacity must be", "Discharge cutoff must be", "Cycles must be"):
        assert words in dialog.problems.text()
    dialog.capacity.setValue(950)
    dialog.cutoff.setValue(1.0)
    dialog.cycles.setValue(2)
    assert dialog.problems.text() == "" and dialog.items[0].capacity == 950
    dialog.done(0)


def test_battery_change_uses_the_new_cutoff_range(qapp, tmp_path):
    store = PresetStore(tmp_path / "p.json", [Preset(**CYCLE, discharge_voltage=1000)])
    dialog = appmod.PresetDialog(store)
    dialog.battery.setCurrentIndex(dialog.battery.findData("liion"))
    assert (dialog.cutoff.minimum(), dialog.cutoff.maximum()) == (2.9, 3.3)
    assert dialog.items[0].discharge_voltage == 3200 and dialog.items[0].problems() == []
    dialog.done(0)


def test_breakin(qapp, tmp_path):
    preset = Preset(**{**CYCLE, "operation": "breakin"})
    assert preset.summary() == "NiMH · Break-in · 2000 mAh"
    dialog = appmod.PresetDialog(PresetStore(tmp_path / "p.json", [preset]))
    assert "printed capacity" in dialog.capacity_hint.text()
    assert "20–30%" not in dialog.capacity_hint.text()
    assert not dialog.form.isRowVisible(dialog.charge)
    dialog.done(0)
    assert "charge at" not in start_several.confirm_text(preset, [1], set())


# ----- the presets window -----


def test_advanced_settings_stay_in_view(qapp):
    dialog = appmod.PresetDialog(PresetStore(config_dir() / "p.json", list(DEFAULT_PRESETS)))
    dialog.list.setCurrentRow(4)  # a cycle: the longest form
    dialog.resize(1100, 700)
    dialog.show()
    qapp.processEvents()
    assert not dialog.scroll.isAncestorOf(dialog.show_adv)
    assert dialog.rect().contains(dialog.show_adv.geometry())
    dialog.show_adv.setChecked(True)
    bar = dialog.scroll.verticalScrollBar()
    assert wait_for(qapp, lambda: bar.value() > 0)
    top = dialog.charge_end.mapTo(dialog.scroll.viewport(), dialog.charge_end.rect().topLeft())
    assert 0 <= top.y() < dialog.scroll.viewport().height()
    dialog.done(0)


# ----- which fields Home Assistant takes -----


def test_asks_again_while_home_assistant_starts(qapp, monkeypatch):
    monkeypatch.setattr(appmod, "SERVICES_RETRY_S", 0.1)
    ha = FakeHA()
    ha.integration_ready = False
    save_settings(Settings(ha.url, TOKEN))
    window = appmod.MainWindow()
    assert wait_for(qapp, lambda: ha.service_questions >= 2)
    # Not known yet, which isn't the same as too old.
    assert window.split_rest is None
    split = Preset(**CYCLE)
    split.set_rests(2, 5)
    assert "Still checking" in window.cannot_start(split)
    ha.integration_ready = True
    assert wait_for(qapp, lambda: window.split_rest is True)
    assert window.cannot_start(split) == "" and not window._services_timer.isActive()
    window.close()


def test_open_windows_follow_an_update(qapp, monkeypatch):
    ha = FakeHA(old=True)
    window = connect(qapp, ha)
    assert window.split_rest is False
    ha.start_fields = FakeHA().start_fields  # updated while the app stayed connected
    seen = {}

    def run(dialog):
        dialog.list.setCurrentRow(4)
        seen["before"] = dialog.adv.isRowVisible(dialog.rest_discharge)
        seen["after"] = wait_for(qapp, lambda: dialog.adv.isRowVisible(dialog.rest_discharge))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(appmod.PresetDialog, "exec", run)
    assert window.edit_presets() is None
    assert seen == {"before": False, "after": True} and window.split_rest is True
    window.close()


def test_lost_answer_keeps_what_was_known(qapp):
    ha = FakeHA()
    window = connect(qapp, ha)
    window._response("services", None, "timed out")
    assert window.split_rest is True and not window._services_timer.isActive()
    window.close()


# ----- changing numbers in Start several -----


def answers(monkeypatch, save, confirm=QMessageBox.StandardButton.Yes, name=None):
    """Answer the save question and then the start confirmation; returns what was asked."""
    asked = []

    def run_save(dialog):
        asked.append("save")
        if name is not None:
            dialog.name.setText(name)
        if save is None:
            return QDialog.DialogCode.Rejected
        dialog._pick(save)
        return QDialog.DialogCode.Accepted

    def run_confirm(box):
        asked.append(box.text())
        return confirm

    monkeypatch.setattr(SaveChangesDialog, "exec", run_save)
    monkeypatch.setattr(QMessageBox, "exec", run_confirm)
    return asked


@pytest.fixture
def several(qapp):
    ha = FakeHA()
    window = connect(qapp, ha)
    dialog = StartSeveralDialog(window)
    window._several_dialog = dialog
    dialog.preset.setCurrentText("NiMH charge")
    yield ha, window, dialog
    window._several_dialog = None
    dialog.done(0)
    window.close()


def test_fields_follow_the_preset(several):
    _ha, window, dialog = several
    shown = lambda: [k for k, box in dialog.boxes.items() if not box.isHidden()]  # noqa: E731
    assert shown() == ["capacity", "charge_current"]
    assert (dialog.capacity.value(), dialog.charge.value()) == (2000, 0.5)
    assert "20–30% above" in dialog.hint.text()
    dialog.preset.setCurrentText("NiMH capacity test")
    assert shown() == ["capacity", "charge_current", "discharge_current"]
    dialog.preset.setCurrentText("Discharge test (EBL 1.5 V AA)")
    assert shown() == ["capacity", "discharge_current"] and dialog.changes() == {}
    # A reading arriving must not undo what was typed.
    dialog.capacity.setValue(950)
    dialog.refresh()
    assert dialog.changes() == {"capacity": 950} and "950 mAh" in dialog.summary.text()


def test_unchanged_preset_asks_nothing_extra(several, monkeypatch, qapp):
    ha, window, dialog = several
    asked = answers(monkeypatch, None)
    dialog.tiles[2].setChecked(True)
    dialog._start()
    assert wait_for(qapp, lambda: not dialog.busy and starts(ha))
    assert "save" not in asked and len(asked) == 1


def test_save_as_new_preset(several, monkeypatch, qapp):
    ha, window, dialog = several
    asked = answers(monkeypatch, SaveChangesDialog.NEW)
    dialog.tiles[2].setChecked(True)
    dialog.tiles[4].setChecked(True)
    dialog.capacity.setValue(950)
    dialog.charge.setValue(0.2)
    dialog._start()
    assert wait_for(qapp, lambda: not dialog.busy)
    # First where to save, then the usual confirmation, with the new numbers.
    assert asked[0] == "save" and "charge at 0.2\u00a0A" in asked[1]
    assert [(d["slot"], d["capacity"], d["charge_current"]) for d in starts(ha)] == [
        ("2", 950, 0.2), ("4", 950, 0.2)]
    name = "NiMH charge 950 mAh, 0.2 A"
    saved = PresetStore.load(config_dir() / "presets.json")
    assert saved.names().index(name) == saved.names().index("NiMH charge") + 1
    assert saved.get("NiMH charge").capacity == 2000 and saved.get(name).capacity == 950
    assert dialog.preset.currentText() == name and dialog.changes() == {}
    # The cards of the started slots show it; the others keep their own.
    assert [window.cards[s].preset.currentText() == name for s in (1, 2, 3, 4)] == [
        False, True, False, True]
    assert json.loads((config_dir() / "selection.json").read_text())["2"] == name


def test_update_current_preset(several, monkeypatch, qapp):
    ha, window, dialog = several
    answers(monkeypatch, SaveChangesDialog.UPDATE)
    count = len(window.presets.presets)
    dialog.tiles[2].setChecked(True)
    dialog.capacity.setValue(950)
    dialog._start()
    assert wait_for(qapp, lambda: not dialog.busy and starts(ha))
    assert starts(ha)[0]["capacity"] == 950
    saved = PresetStore.load(config_dir() / "presets.json")
    assert len(saved.presets) == count and saved.get("NiMH charge").capacity == 950
    assert window.cards[2].preset.currentText() == "NiMH charge"


def test_cancel_keeps_the_numbers(several, monkeypatch):
    ha, window, dialog = several
    asked = answers(monkeypatch, None)
    before = [asdict(p) for p in window.presets.presets]
    dialog.tiles[2].setChecked(True)
    dialog.capacity.setValue(950)
    dialog._start()
    assert asked == ["save"] and starts(ha) == []
    assert [asdict(p) for p in window.presets.presets] == before
    assert dialog.capacity.value() == 950 and dialog.ticked() == [2]


def test_failed_save_starts_nothing(several, monkeypatch):
    ha, window, dialog = several
    answers(monkeypatch, SaveChangesDialog.UPDATE)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[-1]))

    def full(_self):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(PresetStore, "save", full)
    dialog.tiles[2].setChecked(True)
    dialog.capacity.setValue(950)
    dialog._start()
    assert "No space left" in warned[0] and starts(ha) == []
    assert window.presets.get("NiMH charge").capacity == 2000 and dialog.capacity.value() == 950


def test_slot_that_starts_during_the_question_is_left_out(several, monkeypatch, qapp):
    ha, window, dialog = several
    asked = answers(monkeypatch, SaveChangesDialog.UPDATE)
    answer = SaveChangesDialog.exec

    def slow(box):
        ha.push({"sensor.skyrc_mc5000_4036_slot_2_status": "charging"})
        assert wait_for(qapp, lambda: window.cards[2].reading.active)
        return answer(box)

    monkeypatch.setattr(SaveChangesDialog, "exec", slow)
    dialog.tiles[2].setChecked(True)
    dialog.tiles[4].setChecked(True)
    dialog.capacity.setValue(950)
    dialog._start()
    assert wait_for(qapp, lambda: not dialog.busy and starts(ha))
    assert "Slot 2" not in asked[1] and [d["slot"] for d in starts(ha)] == ["4"]


def test_out_of_range_preset_can_be_fixed_here(several):
    _ha, window, dialog = several
    window.presets.get("NiMH charge").capacity = 20000
    dialog._load()
    dialog.tiles[2].setChecked(True)
    assert dialog.capacity.value() == 20000 and not dialog.start.isEnabled()
    assert "Capacity must be" in dialog.blocked.text()
    dialog.capacity.setValue(950)
    assert dialog.start.isEnabled() and dialog.blocked.isHidden()


def test_edit_presets_button(several, monkeypatch):
    _ha, window, dialog = several
    dialog.tiles[2].setChecked(True)
    dialog.tiles[3].setChecked(True)
    dialog.capacity.setValue(950)
    seen = []

    def cancel(editor):
        seen.append(editor._current().name)
        editor.capacity.setValue(1234)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(appmod.PresetDialog, "exec", cancel)
    dialog.edit_btn.click()
    # It opens on the picked preset; cancelling changes nothing here.
    assert seen == ["NiMH charge"] and dialog.capacity.value() == 950

    def add(editor):
        editor._add()
        editor.name.setText("AAA charge")
        editor.capacity.setValue(975)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(appmod.PresetDialog, "exec", add)
    dialog.edit_btn.click()
    assert dialog.preset.currentText() == "AAA charge" and dialog.capacity.value() == 975
    assert dialog.ticked() == [2, 3] and dialog.changes() == {}

    # Emptying the list must not break the window.
    def clear(editor):
        while editor.items:
            editor._delete()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(appmod.PresetDialog, "exec", clear)
    dialog.edit_btn.click()
    assert dialog.blocked.text() == "Add a preset first." and not dialog.start.isEnabled()


def test_unconfirmed_start_also_moves_the_card(several, qapp):
    ha, window, dialog = several
    ha.start_errors["2"] = {"code": "home_assistant_error", "message": "MC5000 command failed: x"}
    ha.start_errors["3"] = {"code": "service_validation_error", "message": "nope"}
    was = window.cards[3].preset.currentText()
    assert was != "NiMH charge"
    dialog.send(window.presets.get("NiMH charge"), [2, 3])
    assert wait_for(qapp, lambda: not dialog.busy)
    assert window.cards[2].preset.currentText() == "NiMH charge"  # may be running it
    assert window.cards[3].preset.currentText() == was  # refused


def test_names(qapp):
    cycle, charge = Preset(**CYCLE), Preset(**CHARGE)
    assert suggest_name(charge, {"charge_current": 0.2}, set()) == "Cycle 0.2 A"
    assert suggest_name(cycle, {"charge_current": 0.2, "discharge_current": 0.1}, set()) == (
        "Cycle chg 0.2 A, dchg 0.1 A")
    assert suggest_name(charge, {"capacity": 950}, {"Cycle 950 mAh"}) == "Cycle 950 mAh (2)"
    dialog = SaveChangesDialog(charge, {"capacity": 950}, {"Cycle"})
    assert dialog.new_btn.isEnabled() and dialog.new_btn.isDefault()
    for bad in ("", "  ", " Cycle "):
        dialog.name.setText(bad)
        assert not dialog.new_btn.isEnabled() and dialog.problem.text()
        assert dialog.update_btn.isEnabled()
    dialog.reject()
    assert dialog.choice is None
