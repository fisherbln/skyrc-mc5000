# Changelog

Releases of the `skyrc_mc5000` integration. A release is published automatically when
the version in `custom_components/skyrc_mc5000/manifest.json` changes on main.

## MC5000 Bench 0.7.0

The integration doesn't change: upgrade the app only.

- Check calibration (in the Charger window): compare each slot's voltage with your own meter. It only takes a reading from an idle slot whose voltage has held still for 35 seconds, asks for a second one before calling a slot off, and keeps every check with its date. If a slot is outside the charger's ±10 mV rating it shows how to adjust it on the charger itself. The app only reads: it never sends a calibration command.
- Compare runs: tick two to four runs in History to see their curves over each other, lined up at the start. Each run has its own letter and dash pattern as well as its color.
- Export CSV: save a run's readings from History, with units in the headers.
- New Home Assistant blueprint that tells you when a run finishes or fails, even with the app closed. You choose how it tells you. See the README.

## v0.6.1

**Integration**
- Reads the charger every 5 seconds instead of 10, so a new battery or a started program shows up sooner. The charger itself measures an idle slot's voltage only about every 20 seconds. Expect up to twice as many recorded values during a run.
- The description of `capacity` says what it does: the slot stops there, even if it isn't finished.

**MC5000 Bench 0.6.1**
- Start several: change the capacity and currents right there. If you do, it asks whether to save them as a new preset or in the current one, and then asks for the usual confirmation. An Edit presets button opens the editor without losing the slots you ticked.
- After starting several slots, each slot's card shows the preset it was started with. Before, its Start button would have sent the old one.
- Presets are held to the ranges in the charger's manual: capacity 100–10,000 mAh, a discharge cutoff range per battery type, 1–3 cycles, rests of 1–120 minutes, end currents of 10–990 mA, −ΔV of 3–12 mV, trickle 50–300 mA or off, time limit 30–1440 minutes or the charger's default. The charger can accept a value outside them and then not follow it: with a 1.25 V NiMH cutoff the cell simply discharged past it. Presets you already have load unchanged; one outside the ranges says what to fix before it can start.
- The capacity field explains that it stops the run, and that break-in needs the printed capacity instead. Break-in no longer shows currents, because the charger sets them itself.
- "Show advanced settings" is always in view in the Presets window, which is also taller.
- If Home Assistant is still starting when the app connects, the app asks again which rest times the integration takes. Before, it stayed on the single rest until you restarted it.

## v0.6.0

**Integration**
- `start_program` takes separate `charge_rest_time` and `discharge_rest_time`. Both are optional and fall back to `rest_time`, so existing automations don't change.

**MC5000 Bench 0.6.0**
- Start several: pick one preset, tick the slots and start them with one confirmation. Each slot gets its own start command; if one fails the others still start, and the window says which failed and why. A start the charger didn't acknowledge is shown as not confirmed and is never retried.
- Separate rests after charging and after discharging for cycle, refresh and break-in presets. Needs integration 0.6.0; with an older one the app keeps the single rest.
- The Charger window shows the installed firmware and whether SkyRC has a newer one.
- Presets can be exported to a file and imported again, with a preview, a choice for names you already have, and a backup of your current presets.
- Saved runs keep the internal resistance the charger measured. Runs saved earlier get it too while Home Assistant still has their history.

## MC5000 Bench 0.5.2

- A Close button at the top right, Ctrl+Q to close and F11 to toggle full screen (full screen has no title bar to close it from).

## v0.5.1

**Integration**
- `get_history` now also returns the curve of a slot's last run after it finishes on its own (the charger keeps it until the next run starts). The response field `running` is renamed `available`, since a finished run has a curve too.
- Clearer description of the curve's resolution: about 300 samples per run, so the interval grows from 1 s to 16 s over an hour-long charge.

**MC5000 Bench 0.5.1**
- Fetches a slot's curve once more after a run ends, so the saved run keeps the charger's detail to the very end, lined up with the run's end time.
- The curve hint says how often the charger sampled ("every 16 s") instead of claiming one sample a second.
- Accepts both `available` (integration 0.5.1) and `running` (0.5.0).

## v0.5.0

First tagged release. From now on Home Assistant's Marketplace (HACS) only offers an update when a new release is published, not on every commit.

**Integration (`skyrc_mc5000`)**
- Per-slot status, voltage, current, capacity, time, resistance, chemistry, operation, error and temperature sensors; stop/start buttons; program pickers.
- `start_program` action with every program field, including cycle order and Li-ion restart voltage.
- Slot N last result sensors: how each run ended, with final mAh and time (kept even when the charger zeroes its counter on an error).
- Charger settings as selects: LCD backlight, screen timeout, keypress beep, notify beep, completion tone.
- USB-C PD port sensors (voltage, current, power, energy, time on) and firmware version, with an update entity that checks SkyRC's update server.
- `get_history`: the 1-second voltage curve the charger keeps for a running slot.
- `send_command`: raw frames for protocol testing (firmware, factory reset and password commands refused).

**MC5000 Bench** (`bench/`): touch-friendly Linux desktop app that works through Home Assistant: presets, charge curves, run history, charger settings.

Requires skyrc-ble with MC5000 support (installed automatically from fisherbln/skyrc-ble until jperquin/skyrc-ble#1 is released).
