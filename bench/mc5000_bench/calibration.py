"""Comparing the charger's voltage with a meter: when to read, what it means, past checks.

Nothing here talks to the charger. Adjusting it is done on the charger itself.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from .charger import SlotReading
from .history import data_dir

RATED_MV = 10  # the manual's voltage accuracy
MAX_ADJUST_MV = 100  # the most the charger's own calibration can change
AGREE_MV = 5  # two readings further apart than this don't confirm each other
# The charger measures an idle slot about every 20 s and Home Assistant asks every 5 s
# (10 s before integration 0.6.1). Home Assistant doesn't say when a new reading equals
# the last one, so a value counts as fresh once it has held for longer than both.
STEADY_S = 35
STEADY_MV = 2
ADJUST_AT_MV = 4200

OK, ADJUST, BEYOND = "ok", "adjust", "beyond"
AGAIN, DISAGREE = "again", "disagree"


class SteadyWatch:
    """Tells when a voltage has held still long enough to compare."""

    def __init__(self) -> None:
        self._points: list[tuple[float, int]] = []

    def add(self, now: float, mv: int | None) -> None:
        if mv is None:
            self._points.clear()
            return
        self._points.append((now, mv))
        while self._spread() > STEADY_MV:
            self._points.pop(0)
        while len(self._points) > 1 and self._points[1][0] <= now - STEADY_S:
            self._points.pop(0)

    def _spread(self) -> int:
        values = [mv for _, mv in self._points]
        return max(values) - min(values)

    def wait_s(self, now: float) -> float | None:
        """Seconds until the reading counts; 0 when it does, None without a reading."""
        if not self._points:
            return None
        return max(0.0, STEADY_S - (now - self._points[0][0]))


def blocked(reading: SlotReading) -> str:
    """Why this slot can't be checked now; empty when it can."""
    if not reading.available:
        return "Not available"
    if reading.active:
        return "Running: check it when it's idle"
    if reading.voltage is None or reading.voltage < 0.5:
        return "Empty: put a rested cell in"
    if abs(reading.current or 0) >= 0.005:
        return "Current is flowing: check it when it's idle"
    return ""


def parse_meter(text: str) -> int:
    """A meter reading in volts, as millivolts. ValueError says what's wrong."""
    text = text.strip().replace(",", ".")
    if not re.fullmatch(r"\d*\.?\d+", text):
        raise ValueError("Type your meter's reading in volts, like 1.312.")
    if not re.fullmatch(r"\d*\.\d{3,}", text):
        raise ValueError("Type at least three decimals, like 1.312.")
    mv = round(float(text) * 1000)
    if not 500 <= mv <= 5000:
        raise ValueError("That isn't a cell voltage. Type the reading in volts, like 1.312.")
    return mv


@dataclass
class Check:
    """One finished comparison. The error is the charger's reading minus the meter's."""

    when: str  # ISO time
    slot: int
    charger_mv: int
    meter_mv: int
    verdict: str  # OK, ADJUST or BEYOND
    first_charger_mv: int | None = None  # the reading a second one confirmed
    first_meter_mv: int | None = None
    adjusted: bool = False  # the charger was adjusted since the check before
    before_mv: int | None = None  # the error that adjustment was for

    @property
    def error_mv(self) -> int:
        return self.charger_mv - self.meter_mv


class SlotCheck:
    """One slot's comparison: a second reading is needed before calling it off."""

    def __init__(self) -> None:
        self.first: tuple[int, int] | None = None

    def submit(self, charger_mv: int, meter_mv: int) -> str:
        """OK, ADJUST, BEYOND (finished), AGAIN (read once more) or DISAGREE (start over)."""
        error = charger_mv - meter_mv
        if self.first is None:
            if abs(error) <= RATED_MV:
                return OK
            self.first = (charger_mv, meter_mv)
            return AGAIN
        if abs(error - (self.first[0] - self.first[1])) > AGREE_MV:
            self.first = None
            return DISAGREE
        if abs(error) <= RATED_MV:
            return OK
        return BEYOND if abs(error) > MAX_ADJUST_MV else ADJUST


class CheckLog:
    """Every finished check, oldest first, in one JSON file."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_dir() / "calibration.json")
        self.checks: list[Check] = []
        try:
            raw = json.loads(self.path.read_text())
            known = set(Check.__dataclass_fields__)
            self.checks = [Check(**{k: v for k, v in item.items() if k in known})
                           for item in raw["checks"]]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            # Keep a file this version can't read instead of writing over it.
            aside = self.path.with_name(f"calibration-unreadable-{datetime.now():%Y%m%d-%H%M%S}.json")
            try:
                self.path.replace(aside)
            except OSError:
                pass

    def of(self, slot: int) -> list[Check]:
        return [c for c in self.checks if c.slot == slot]

    def last(self, slot: int) -> Check | None:
        return next(reversed(self.of(slot)), None)

    def add(self, check: Check) -> None:
        """Save a check; raises OSError (and keeps nothing) when it can't be written."""
        checks = [*self.checks, check]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "checks": [asdict(c) for c in checks]}, indent=2) + "\n")
        tmp.replace(self.path)
        self.checks = checks


def off_by(error_mv: int) -> str:
    if error_mv == 0:
        return "exactly what your meter reads"
    return f"{abs(error_mv)} mV {'higher' if error_mv > 0 else 'lower'} than your meter"


def adjust_steps(check: Check) -> str:
    """What to do on the charger, for a slot that two readings put outside the rating."""
    steps = []
    if abs(check.charger_mv - ADJUST_AT_MV) > 100:
        steps.append("First repeat this check with a charged, rested Li-ion cell at about 4.20 V: "
                     "that's the voltage the charger is adjusted at. Adjust only if it's off there too.")
    else:
        steps.append(f"Leave the rested 4.20 V Li-ion cell in slot {check.slot}.")
    steps += [
        "With no slot running, hold the charger's SLOT button for 10 seconds to open "
        "Voltage Calibration.",
        f"Pick slot {check.slot} with the scroll wheel. Measure at the slot's metal contacts and "
        "set that value, to three decimals. It can change by 0.1 V at most.",
        "Choose Save. The charger restarts. Do one slot at a time.",
        "Come back here and check the slot again.",
    ]
    return ("To adjust it, on the charger itself:\n"
            + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
            + "\nA wrong value makes the charger overcharge lithium cells. If SkyRC's current "
              "manual describes this differently, follow the manual.")
