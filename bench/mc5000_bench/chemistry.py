"""What the MC5000 offers per battery chemistry.

Mirrors the skyrc_mc5000 integration (and the skyrc-ble library) so presets
can be checked here before they are sent to Home Assistant.
"""
from __future__ import annotations

# Chemistry key (as the integration's start_program service names it) -> label.
CHEMISTRIES: dict[str, str] = {
    "liion": "Li-ion",
    "liion_hv": "Li-ion HV (4.35 V)",
    "lifepo4": "LiFePO4",
    "nimh": "NiMH",
    "nicd": "NiCd",
    "eneloop": "Eneloop",
    "nizn": "NiZn",
    "ram": "RAM",
    "lto": "LTO",
    "naion": "Na-ion",
}

OPERATION_LABELS: dict[str, str] = {
    "charge": "Charge",
    "storage": "Storage",
    "discharge": "Discharge",
    "cycle": "Cycle",
    "refresh": "Refresh",
    "breakin": "Break-in",
}

_LI_OPS = ["charge", "storage", "discharge", "cycle"]
_NI_OPS = ["charge", "discharge", "cycle", "refresh", "breakin"]
_BASIC_OPS = ["charge", "discharge", "cycle"]

OPERATIONS: dict[str, list[str]] = {
    "liion": _LI_OPS,
    "liion_hv": _LI_OPS,
    "lifepo4": _LI_OPS,
    "lto": _LI_OPS,
    "naion": _LI_OPS,
    "nimh": _NI_OPS,
    "nicd": _NI_OPS,
    "eneloop": _NI_OPS,
    "nizn": _BASIC_OPS,
    "ram": _BASIC_OPS,
}

# Full-charge voltage per chemistry (mV); the integration refuses higher.
MAX_CHARGE_MV: dict[str, int] = {
    "liion": 4200,
    "liion_hv": 4350,
    "lifepo4": 3650,
    "nimh": 1650,
    "nicd": 1650,
    "eneloop": 1650,
    "nizn": 1900,
    "ram": 1650,
    "lto": 2850,
    "naion": 4000,
}

# Charger default discharge cutoff (mV).
DISCHARGE_MV: dict[str, int] = {
    "liion": 3200,
    "liion_hv": 3400,
    "lifepo4": 2900,
    "nimh": 900,
    "nicd": 900,
    "eneloop": 900,
    "nizn": 1100,
    "ram": 900,
    "lto": 1800,
    "naion": 2000,
}

# Charger default storage voltage (mV), used by the storage operation.
STORAGE_MV: dict[str, int] = {
    "liion": 3800,
    "liion_hv": 3900,
    "lifepo4": 3300,
    "lto": 2400,
    "naion": 3500,
}

# Discharge cutoffs the charger offers (mV), from its manual. It doesn't refuse
# others: a NiMH cutoff of 1.25 V was ignored and the cell discharged below it.
CUTOFF_MV: dict[str, tuple[int, int]] = {
    "liion": (2900, 3300),
    "liion_hv": (2600, 3800),
    "lifepo4": (2600, 3000),
    "nimh": (600, 1000),
    "nicd": (600, 1000),
    "eneloop": (600, 1000),
    "nizn": (900, 1600),
    "ram": (500, 1300),
    "lto": (1500, 2300),
    "naion": (1500, 3500),
}

# The integration takes at most 3 A for charging; the charger itself goes to 5 A.
CHARGE_A = (0.05, 3.0)
# The rest are the manual's own ranges.
DISCHARGE_A = (0.05, 2.0)
CAPACITY_MAH = (100, 10000)
END_MA = (10, 990)
REST_MIN = (1, 120)
CYCLES = (1, 3)
DELTA_MV = (3, 12)
TRICKLE_MA = (50, 300)  # or 0, off
TIME_LIMIT_MIN = (30, 1440)  # or 0, the charger's default

# Modes that both charge and discharge, so a rest can follow either one.
SPLIT_REST_OPERATIONS = {"cycle", "refresh", "breakin"}

ACTIVE_STATUSES = {"charging", "discharging", "resting"}

STATUS_LABELS: dict[str, str] = {
    "standby": "Idle",
    "ready": "Ready",
    "charging": "Charging",
    "discharging": "Discharging",
    "resting": "Resting",
    "done": "Done",
}


def uses_charge(operation: str) -> bool:
    return operation != "discharge"


def uses_discharge(operation: str) -> bool:
    return operation != "charge"


def sets_currents(operation: str) -> bool:
    """Break-in works its currents out from the capacity (0.1C and 0.2C)."""
    return operation != "breakin"


def capacity_hint(operation: str) -> str:
    if operation == "breakin":
        return "Break-in: enter the printed capacity. The charger sets its currents from it."
    return ("The slot stops at this many mAh, even if it isn't finished. "
            "Set it 20–30% above the printed capacity.")


def uses_rest(operation: str) -> bool:
    return operation == "storage" or operation in SPLIT_REST_OPERATIONS


def label(chemistry: str | None) -> str:
    return CHEMISTRIES.get(chemistry or "", chemistry or "?")


def operation_label(operation: str | None) -> str:
    return OPERATION_LABELS.get(operation or "", operation or "?")


NICKEL = {"nimh", "nicd", "eneloop"}
LITHIUM = {"liion", "liion_hv", "lifepo4", "lto", "naion"}

CYCLE_MODES: dict[str, str] = {
    "charge_discharge": "Charge, then discharge (ends empty)",
    "discharge_charge": "Discharge, then charge (ends charged)",
}
CYCLE_SHORT = {"charge_discharge": "C→D", "discharge_charge": "D→C"}
