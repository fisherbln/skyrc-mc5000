"""Slot presets: named programs saved on this computer."""
from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from . import chemistry as chem


@dataclass
class Preset:
    name: str
    battery_type: str
    operation: str
    capacity: int
    charge_current: float = 0.5
    discharge_current: float = 0.5
    # Optional overrides; None means the charger's default for the chemistry.
    storage_voltage: int | None = None
    discharge_voltage: int | None = None
    cycle_count: int = 1
    note: str = ""
    # Advanced settings (charger defaults unless changed).
    charge_voltage: int | None = None  # mV; None = the chemistry's full charge
    cycle_mode: str = "charge_discharge"
    charge_end_current: int = 100  # mA
    discharge_end_current: int = 100  # mA
    rest_time: int = 10  # minutes between phases
    delta_v: int = 6  # mV, nickel full-charge detection
    trickle_current: int = 0  # mA, nickel only
    protection_temperature: int = 60  # °C
    protection_time: int = 0  # minutes, 0 = charger default
    restart_voltage: int = 0  # mV, lithium recharge threshold, 0 = off
    # Separate rests (minutes) after charging and discharging; None = rest_time.
    charge_rest_time: int | None = None
    discharge_rest_time: int | None = None

    def rests(self) -> tuple[int, int]:
        """Minutes of rest after charging and after discharging."""
        charge = self.rest_time if self.charge_rest_time is None else self.charge_rest_time
        discharge = (
            self.rest_time if self.discharge_rest_time is None else self.discharge_rest_time
        )
        return charge, discharge

    def set_rests(self, charge: int, discharge: int) -> None:
        self.rest_time = charge
        same = charge == discharge
        self.charge_rest_time = None if same else charge
        self.discharge_rest_time = None if same else discharge

    @property
    def splits_rest(self) -> bool:
        """Needs the integration's separate rest fields (0.6.0 or later)."""
        charge, discharge = self.rests()
        return self.operation in chem.SPLIT_REST_OPERATIONS and charge != discharge

    def problems(self) -> list[str]:
        """Reasons the preset can't be sent; empty when it is fine."""
        out: list[str] = []
        if not self.name.strip():
            out.append("Give the preset a name.")
        if self.battery_type not in chem.CHEMISTRIES:
            out.append(f"Unknown battery type {self.battery_type!r}.")
            return out
        if self.operation not in chem.OPERATIONS[self.battery_type]:
            out.append(
                f"{chem.label(self.battery_type)} has no "
                f"{chem.operation_label(self.operation).lower()} mode."
            )
        lo, hi = chem.CAPACITY_MAH
        if not lo <= self.capacity <= hi:
            out.append(f"Capacity must be {lo}–{hi} mAh.")
        if chem.uses_charge(self.operation):
            lo, hi = chem.CHARGE_A
            if not lo <= self.charge_current <= hi:
                out.append(f"Charge current must be {lo}–{hi} A.")
        if chem.uses_discharge(self.operation):
            lo, hi = chem.DISCHARGE_A
            if not lo <= self.discharge_current <= hi:
                out.append(f"Discharge current must be {lo}–{hi} A.")
        if self.storage_voltage is not None:
            if self.operation != "storage":
                out.append("Storage voltage only applies to the storage mode.")
            elif not 2000 <= self.storage_voltage <= chem.MAX_CHARGE_MV[self.battery_type]:
                out.append(
                    "Storage voltage must be between 2.00 V and "
                    f"{chem.MAX_CHARGE_MV[self.battery_type] / 1000:.2f} V."
                )
        top = chem.MAX_CHARGE_MV[self.battery_type]
        if self.discharge_voltage is not None:
            lo, hi = chem.CUTOFF_MV[self.battery_type]
            if self.operation in ("charge", "storage"):
                lo, hi = 500, top - 1  # not used to end the run, so only what can be sent
            if not lo <= self.discharge_voltage <= hi:
                out.append(f"Discharge cutoff must be {lo / 1000:.2f}–{hi / 1000:.2f} V "
                           f"for {chem.label(self.battery_type)}.")
        if self.charge_voltage is not None and not 1000 <= self.charge_voltage <= top:
            out.append(f"Charge voltage can't be above {top / 1000:.2f} V for this battery.")
        if self.cycle_mode not in chem.CYCLE_MODES:
            out.append("Unknown cycle order.")
        # Below, a setting only counts in the modes that use it, so a leftover value
        # in an older preset doesn't stop it from being used.
        charges, discharges = chem.uses_charge(self.operation), chem.uses_discharge(self.operation)
        nickel_charge = charges and self.battery_type in chem.NICKEL

        def check(label: str, value: int, limits: tuple[int, int], unit: str,
                  used: bool, zero: str = "") -> None:
            lo, hi = limits
            if used and not lo <= value <= hi and not (zero and value == 0):
                out.append(f"{label} must be {lo}–{hi}{unit}{f', or 0 for {zero}' if zero else ''}.")

        check("Cycles", self.cycle_count, chem.CYCLES, "", self.operation == "cycle")
        check("Charge end current", self.charge_end_current, chem.END_MA, " mA", charges)
        check("Discharge end current", self.discharge_end_current, chem.END_MA, " mA", discharges)
        rests = self.rests() if self.operation in chem.SPLIT_REST_OPERATIONS else (self.rest_time,)
        for rest in rests:
            check("Rest time", rest, chem.REST_MIN, " min", chem.uses_rest(self.operation))
        check("−ΔV", self.delta_v, chem.DELTA_MV, " mV", nickel_charge)
        check("Trickle current", self.trickle_current, chem.TRICKLE_MA, " mA", nickel_charge, "off")
        check("Time limit", self.protection_time, chem.TIME_LIMIT_MIN, " min", True,
              "the charger's default")
        # What the integration can send at all, whether or not the mode uses it.
        if not (1 <= self.cycle_count <= 99 and 0 <= self.charge_end_current <= 3000
                and 0 <= self.discharge_end_current <= 3000 and 0 <= self.delta_v <= 20
                and 0 <= self.trickle_current <= 300 and self.trickle_current % 10 == 0
                and all(0 <= rest <= 999 for rest in (self.rest_time, *self.rests()))):
            out = out or ["Trickle current goes in 10 mA steps." if self.trickle_current % 10
                          else "An advanced setting this mode doesn't use is out of range."]
        if not 20 <= self.protection_temperature <= 71:
            out.append("Temperature limit must be 20–71 °C.")
        if self.restart_voltage and not 1000 <= self.restart_voltage < top:
            out.append("Restart voltage must be below the full-charge voltage.")
        return list(dict.fromkeys(out))  # two rests can give the same message twice

    def currents(self) -> list[str]:
        parts = []
        if not chem.sets_currents(self.operation):
            return parts
        if chem.uses_charge(self.operation):
            parts.append(f"chg {self.charge_current:g} A")
        if chem.uses_discharge(self.operation):
            parts.append(f"dchg {self.discharge_current:g} A")
        return parts

    def summary(self) -> str:
        parts = [chem.label(self.battery_type), chem.operation_label(self.operation)]
        parts.extend(self.currents())
        if self.operation == "storage":
            mv = self.storage_voltage or chem.STORAGE_MV.get(self.battery_type)
            if mv:
                parts.append(f"to {mv / 1000:.2f} V")
        if self.charge_voltage and self.charge_voltage != chem.MAX_CHARGE_MV[self.battery_type]:
            parts.append(f"to {self.charge_voltage / 1000:.2f} V")
        if self.operation == "cycle":
            parts.append(f"{chem.CYCLE_SHORT.get(self.cycle_mode, '?')} ×{self.cycle_count}")
        parts.append(f"{self.capacity} mAh")
        return " · ".join(parts)

    def service_data(self, slot: int, config_entry_id: str | None = None) -> dict[str, Any]:
        """Data for the skyrc_mc5000.start_program service."""
        charge_rest, discharge_rest = self.rests()
        split = self.splits_rest
        data: dict[str, Any] = {
            "slot": str(slot),
            "battery_type": self.battery_type,
            "operation": self.operation,
            "capacity": int(self.capacity),
            "charge_current": round(float(self.charge_current), 2),
            "discharge_current": round(float(self.discharge_current), 2),
            "cycle_count": int(self.cycle_count),
        }
        if self.operation == "storage":
            data["storage_voltage"] = int(
                self.storage_voltage or chem.STORAGE_MV[self.battery_type]
            )
        if self.discharge_voltage is not None:
            data["discharge_voltage"] = int(self.discharge_voltage)
        if self.charge_voltage is not None:
            data["charge_voltage"] = int(self.charge_voltage)
        data.update({
            "charge_end_current": int(self.charge_end_current),
            "discharge_end_current": int(self.discharge_end_current),
            "rest_time": int(charge_rest if split or charge_rest == discharge_rest
                             else self.rest_time),
            "delta_v": int(self.delta_v),
            "trickle_current": int(self.trickle_current),
            "protection_temperature": int(self.protection_temperature),
            "protection_time": int(self.protection_time),
        })
        # Only sent when changed, so integration versions before 0.2.4 still work.
        if self.operation == "cycle" and self.cycle_mode != "charge_discharge":
            data["cycle_mode"] = self.cycle_mode
        if self.restart_voltage:
            data["restart_voltage"] = int(self.restart_voltage)
        # Integration 0.6.0+; only sent when the two rests really differ.
        if split:
            data["charge_rest_time"] = int(charge_rest)
            data["discharge_rest_time"] = int(discharge_rest)
        if config_entry_id:
            data["config_entry_id"] = config_entry_id
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Preset":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})


DEFAULT_PRESETS: list[Preset] = [
    Preset("Eneloop charge", "eneloop", "charge", 2000, charge_current=1.0),
    Preset("NiMH charge", "nimh", "charge", 2000, charge_current=0.5),
    Preset("Li-ion charge", "liion", "charge", 5000, charge_current=1.0,
           note="18650 / 21700, to 4.20 V"),
    Preset("Li-ion storage", "liion", "storage", 5000, charge_current=1.0,
           discharge_current=1.0, storage_voltage=3800),
    Preset("NiMH capacity test", "nimh", "cycle", 2000, charge_current=0.5,
           discharge_current=0.5, cycle_count=2, cycle_mode="discharge_charge",
           note="Discharge, charge, measure, charge: ends charged"),
    Preset("Li-ion capacity test", "liion", "cycle", 5000, charge_current=1.0,
           discharge_current=1.0, note="Charges, then discharges: ends empty (run Li-ion storage after)"),
    Preset("Discharge test (EBL 1.5 V AA)", "nimh", "discharge", 3000,
           discharge_current=0.5, discharge_voltage=1000,
           note="Discharge only: these cells charge over USB"),
]


@dataclass
class PresetStore:
    path: Path
    presets: list[Preset] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "PresetStore":
        store = cls(path)
        if path.exists():
            raw = json.loads(path.read_text())
            store.presets = [Preset.from_dict(p) for p in raw.get("presets", [])]
        else:
            store.presets = [Preset(**asdict(p)) for p in DEFAULT_PRESETS]
            store.save()
        return store

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"presets": [asdict(p) for p in self.presets]}, indent=2) + "\n"
        )
        tmp.replace(self.path)

    def backup(self) -> Path | None:
        """Copy the saved presets next to the original, under a dated name."""
        if not self.path.exists():
            return None
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = self.path.with_name(f"{self.path.stem}-backup-{stamp}.json")
        n = 2
        while target.exists():
            target = self.path.with_name(f"{self.path.stem}-backup-{stamp}-{n}.json")
            n += 1
        shutil.copy2(self.path, target)
        return target

    def names(self) -> list[str]:
        return [p.name for p in self.presets]

    def get(self, name: str) -> Preset | None:
        return next((p for p in self.presets if p.name == name), None)
