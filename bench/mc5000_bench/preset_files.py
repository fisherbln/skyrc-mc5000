"""Presets as a file: export, and import with every value checked first.

An imported file can come from anywhere, so nothing in it is trusted: each value's
type is checked before Preset.problems() looks at it (which assumes the types).
"""
from __future__ import annotations

import json
import math
from dataclasses import MISSING, asdict, dataclass, field, fields
from typing import Any

from .presets import Preset

FORMAT = "mc5000-bench-presets"
VERSION = 1
MAX_BYTES = 1024 * 1024
MAX_NAME = 200

ADD, KEEP_BOTH, REPLACE, SKIP = "add", "both", "replace", "skip"


class PresetFileError(ValueError):
    """The file as a whole can't be used; the message is for the user."""


@dataclass
class ImportItem:
    name: str
    preset: Preset | None = None  # None when it can't be imported
    problems: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)  # fields this version doesn't know


def export_text(presets: list[Preset]) -> str:
    return json.dumps(
        {"format": FORMAT, "version": VERSION, "presets": [asdict(p) for p in presets]},
        indent=2, ensure_ascii=False,
    ) + "\n"


def _words(name: str) -> str:
    return name.replace("_", " ").capitalize()


def _checked(kind: str, value: Any) -> Any:
    """The value as the field's type; raises ValueError when it isn't one."""
    base, _, optional = kind.partition(" | ")
    if value is None and optional == "None":
        return None
    if base == "str" and isinstance(value, str):
        return " ".join(value.split())
    if base in ("int", "float") and isinstance(value, (int, float)) and not isinstance(value, bool):
        if math.isfinite(value) and abs(value) < 1e9:
            if base == "float":
                return float(value)
            if value == int(value):
                return int(value)
    raise ValueError


def _read_item(raw: Any, position: int) -> ImportItem:
    if not isinstance(raw, dict):
        return ImportItem(f"Preset {position}", problems=["Not a preset."])
    name = raw.get("name")
    name = " ".join(name.split())[:MAX_NAME] if isinstance(name, str) else ""
    item = ImportItem(name or f"Preset {position}")
    values: dict[str, Any] = {}
    for f in fields(Preset):
        if f.name not in raw:
            if f.default is MISSING:
                item.problems.append(f"{_words(f.name)} is missing.")
            continue
        try:
            values[f.name] = _checked(str(f.type), raw[f.name])
        except (ValueError, OverflowError):
            item.problems.append(f"{_words(f.name)} isn't valid.")
    item.ignored = sorted(str(k)[:40] for k in raw if k not in Preset.__dataclass_fields__)
    if item.problems:
        return item
    preset = Preset(**values)
    if len(preset.name) > MAX_NAME:
        item.problems.append(f"The name is longer than {MAX_NAME} characters.")
    item.problems.extend(preset.problems())
    if not item.problems:
        item.preset = preset
    return item


def read_text(text: str) -> list[ImportItem]:
    """Every preset in an exported file, each with its problems (if any)."""
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError) as err:
        raise PresetFileError("That file isn't a preset export (it isn't valid JSON).") from err
    if not isinstance(raw, dict) or raw.get("format") != FORMAT:
        raise PresetFileError("That file isn't an MC5000 Bench preset export.")
    version = raw.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise PresetFileError("That preset export has no valid format version.")
    if version > VERSION:
        raise PresetFileError(
            f"That file uses preset format {version}; this app reads up to {VERSION}. "
            "Update MC5000 Bench first."
        )
    presets = raw.get("presets")
    if not isinstance(presets, list) or not presets:
        raise PresetFileError("That file has no presets in it.")
    return [_read_item(item, i) for i, item in enumerate(presets, 1)]


def read_file(path: str) -> list[ImportItem]:
    try:
        with open(path, "rb") as fh:
            data = fh.read(MAX_BYTES + 1)
    except OSError as err:
        raise PresetFileError(f"Couldn't read the file: {err.strerror or err}") from err
    if len(data) > MAX_BYTES:
        raise PresetFileError("That file is too big to be a preset export.")
    try:
        return read_text(data.decode("utf-8-sig"))
    except UnicodeDecodeError as err:
        raise PresetFileError("That file isn't a preset export (it isn't text).") from err


def choices(item: ImportItem, existing: list[Preset], earlier: list[ImportItem]) -> list[str]:
    """What can be done with an item, the suggested choice first."""
    if item.preset is None:
        return [SKIP]
    same_name = [p for p in existing if p.name.strip() == item.preset.name]
    same_name += [i.preset for i in earlier if i.preset and i.preset.name == item.preset.name]
    if not same_name:
        return [ADD, SKIP]
    if item.preset in same_name:
        return [SKIP, KEEP_BOTH, REPLACE]  # an identical copy is already there
    return [KEEP_BOTH, REPLACE, SKIP]


def free_name(name: str, taken: set[str]) -> str:
    n = 2
    while f"{name} ({n})" in taken:
        n += 1
    return f"{name} ({n})"


def merge(existing: list[Preset], picked: list[tuple[ImportItem, str]]) -> list[Preset]:
    """The preset list after an import. The input list and presets are left alone."""
    out = [Preset(**asdict(p)) for p in existing]
    for item, choice in picked:
        if item.preset is None or choice == SKIP:
            continue
        new = Preset(**asdict(item.preset))
        names = [p.name.strip() for p in out]
        if new.name not in names:
            out.append(new)
        elif choice == REPLACE:
            out[names.index(new.name)] = new
        else:
            new.name = free_name(new.name, set(names))
            out.append(new)
    return out
