"""The calibration check: when a reading counts, what two readings mean, the log."""
from __future__ import annotations

import json

import pytest

from mc5000_bench import calibration as cal
from mc5000_bench import calibration_ui
from mc5000_bench.charger import SlotReading

from fakeha import FakeHA
from test_phase1 import _dirs, connect, qapp, wait_for  # noqa: F401 - fixtures

VOLTAGE = "sensor.skyrc_mc5000_4036_slot_{}_voltage"


def test_reading_counts_once_it_has_held_still():
    watch = cal.SteadyWatch()
    assert watch.wait_s(0) is None
    for t in range(0, 20):
        watch.add(t, 1312)
    assert watch.wait_s(19) == cal.STEADY_S - 19
    watch.add(20, 1320)  # still settling: the wait starts over
    assert watch.wait_s(20) == cal.STEADY_S
    for t in range(21, 60):
        watch.add(t, 1320 + t % 2)
    assert watch.wait_s(59) == 0
    watch.add(60, None)  # cell out, slot started or Home Assistant gone
    assert watch.wait_s(60) is None


def test_slow_drift_never_counts():
    watch = cal.SteadyWatch()
    for t in range(0, 300):
        watch.add(t, 1400 - t // 5)
        assert watch.wait_s(t) > 0


@pytest.mark.parametrize("reading, why", [
    (SlotReading(1), "Not available"),
    (SlotReading(1, True, "charging", 1.4, 1.0), "Running"),
    (SlotReading(1, True, "resting", 1.4, 0.0), "Running"),
    (SlotReading(1, True, "standby", 0.0, 0.0), "Empty"),
    (SlotReading(1, True, "done", 1.45, 0.05), "Current is flowing"),  # trickle
])
def test_only_idle_slots(reading, why):
    assert cal.blocked(reading).startswith(why)


def test_idle_slot_can_be_checked():
    assert cal.blocked(SlotReading(1, True, "standby", 1.312, 0.0)) == ""
    assert cal.blocked(SlotReading(1, True, "done", 1.45, None)) == ""


def test_meter_reading():
    assert cal.parse_meter(" 1.312 ") == 1312
    assert cal.parse_meter("4,1987") == 4199
    assert cal.parse_meter(".950") == 950
    for bad in ("", "abc", "1.3", "1312", "1.3.12", "-1.312", "12.600", "0.012", "nan"):
        with pytest.raises(ValueError):
            cal.parse_meter(bad)


@pytest.mark.parametrize("readings, verdicts", [
    ([(1312, 1302)], [cal.OK]),  # exactly at the rating
    ([(1302, 1312)], [cal.OK]),
    ([(1313, 1302), (1314, 1302)], [cal.AGAIN, cal.ADJUST]),
    ([(1301, 1312), (1301, 1312)], [cal.AGAIN, cal.ADJUST]),
    ([(1313, 1302), (1311, 1302)], [cal.AGAIN, cal.OK]),
    ([(1330, 1302), (1303, 1302)], [cal.AGAIN, cal.DISAGREE]),
    ([(1330, 1302), (1303, 1302), (1303, 1302)], [cal.AGAIN, cal.DISAGREE, cal.OK]),
    ([(4300, 4200), (4300, 4200)], [cal.AGAIN, cal.ADJUST]),
    ([(4301, 4200), (4301, 4200)], [cal.AGAIN, cal.BEYOND]),
])
def test_verdicts(readings, verdicts):
    check = cal.SlotCheck()
    assert [check.submit(*r) for r in readings] == verdicts


def test_log_survives_and_is_never_written_over(tmp_path):
    path = tmp_path / "x" / "calibration.json"
    log = cal.CheckLog(path)
    assert log.last(1) is None
    log.add(cal.Check("2026-01-01T10:00:00+00:00", 1, 1330, 1310, cal.ADJUST, 1331, 1310))
    log.add(cal.Check("2026-01-01T11:00:00+00:00", 1, 1311, 1310, cal.OK, adjusted=True, before_mv=20))
    again = cal.CheckLog(path)
    assert again.checks == log.checks and again.last(1).error_mv == 1 and again.of(2) == []
    # A later version's extra field doesn't stop this one from reading the file.
    raw = json.loads(path.read_text())
    raw["checks"][0]["new"] = 1
    path.write_text(json.dumps(raw))
    assert cal.CheckLog(path).checks == log.checks
    path.write_text("{broken")
    assert cal.CheckLog(path).checks == []
    (aside,) = path.parent.glob("calibration-unreadable-*.json")
    assert aside.read_text() == "{broken"


def test_steps_ask_for_a_full_lithium_cell_first():
    low = cal.adjust_steps(cal.Check("", 3, 1330, 1310, cal.ADJUST))
    assert "First repeat this check" in low and "4.20 V" in low
    full = cal.adjust_steps(cal.Check("", 3, 4215, 4200, cal.ADJUST))
    assert "First repeat" not in full
    for text in (low, full):
        assert "SLOT button for 10 seconds" in text and "0.1 V at most" in text
        assert "follow the manual" in text


def settled(dialog, monkeypatch):
    """Let the steady time pass without waiting for it."""
    now = calibration_ui.time.monotonic()
    monkeypatch.setattr(calibration_ui.time, "monotonic", lambda: now + 100)
    dialog.tick()


def compare(dialog, text):
    dialog.meter.setText(text)
    dialog.save.click()


def test_dialog(qapp, monkeypatch):
    ha = FakeHA()
    window = connect(qapp, ha)
    calls = len(ha.calls)
    dialog = calibration_ui.CalibrationDialog(window)
    window._calibration_dialog = dialog
    assert dialog.slot == 3  # 1 is running, 2 and 4 are empty
    dialog.meter.setText("3.800")
    assert not dialog.save.isEnabled()  # hasn't settled yet
    dialog.record()  # nor does Enter get around it
    assert dialog.log.checks == []
    settled(dialog, monkeypatch)
    assert dialog.save.isEnabled()
    assert "Steady" in dialog.state.text() and "Running" in dialog.tiles[1].text()

    compare(dialog, "3.8")
    assert "three decimals" in dialog.result.text() and dialog.log.checks == []
    compare(dialog, "3.799")
    assert "3 mV higher" in dialog.result.text() and "no adjustment" in dialog.result.text()
    assert not dialog.todo.text() and dialog.table.item(0, 3).text() == "+3 mV"
    assert dialog.adjusted.isHidden()

    # Outside the rating: a second reading before any advice.
    compare(dialog, "3.780")
    assert "once more" in dialog.result.text() and "SLOT" not in dialog.todo.text()
    assert len(dialog.log.checks) == 1
    compare(dialog, "3.781")
    assert "SLOT button" in dialog.todo.text()
    last = dialog.log.last(3)
    assert (last.verdict, last.error_mv, last.first_meter_mv) == (cal.ADJUST, 21, 3780)

    # After adjusting: the check remembers what it was before.
    assert not dialog.adjusted.isHidden()
    dialog.adjusted.click()
    compare(dialog, "3.801")
    last = dialog.log.last(3)
    assert last.adjusted and last.before_mv == 21 and last.verdict == cal.OK
    assert "was +21 mV, adjusted" in dialog.table.item(0, 4).text()
    assert dialog.adjusted.isHidden()

    # The reading moves: it has to settle again.
    ha.push({VOLTAGE.format(3): "3.790"})
    assert wait_for(qapp, lambda: dialog.reading.text() == "3.790 V")
    dialog.meter.setText("3.790")
    assert not dialog.save.isEnabled()
    # Home Assistant gone: no old value to compare with.
    window._set_status("error", "gone")
    dialog.tick()
    assert dialog.reading.text() == "–" and not dialog.save.isEnabled()
    assert len(ha.calls) == calls  # nothing was sent, not even a read
    dialog.done(0)
    assert calibration_ui.CalibrationDialog(window).log.last(3).before_mv == 21
    window.close()


def test_a_check_that_cannot_be_saved_says_so(qapp, monkeypatch):
    ha = FakeHA()
    window = connect(qapp, ha)
    dialog = calibration_ui.CalibrationDialog(window)
    settled(dialog, monkeypatch)

    def full(_check):
        raise OSError(28, "No space left on device")

    dialog.log.add = full
    compare(dialog, "3.800")
    assert "couldn't be saved: No space left" in dialog.result.text()
    dialog.done(0)
    window.close()
