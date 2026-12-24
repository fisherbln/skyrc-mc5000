# MC5000 Bench

A touch-friendly Linux desktop app for a SkyRC MC5000 that's set up in Home
Assistant with the `skyrc_mc5000` integration from this repository (0.2.4 or
later for cycle order and restart voltage, 0.6.0 for separate rest times).

Home Assistant keeps its Bluetooth connection to the charger. This app never talks
Bluetooth: it reads the charger's entities and sends commands through Home
Assistant's WebSocket API, so you can use it alongside the dashboard.

![MC5000 Bench](screenshot.png)

![Run history with a curve](screenshot-history.png)

- Four slot cards with live voltage, current, mAh, time and internal resistance.
- A preset picker on every slot: pick "Eneloop charge" or "Li-ion storage", press
  Start, confirm.
- **Start several:** one preset on the slots you tick, with one confirmation. You can
  change the capacity and currents there; it then asks whether to save them as a new
  preset or in the current one. Running and unavailable slots can't be ticked. Each slot gets its own start command, so if
  one fails the others still start, and the window says which failed and why. "Not
  confirmed" means the charger didn't acknowledge the start and the slot may be
  running: look at the charger before trying again.
- Presets you can add, copy, reorder and edit (battery type, mode, currents,
  capacity, storage voltage, discharge cutoff, cycles and cycle order). The modes
  offered follow what the charger allows for each chemistry, and values are
  limited to the ranges in the charger's manual (charging to the integration's 3 A).
- **Capacity is a safety cut-off:** the slot stops at that many mAh, even if it isn't
  finished. Set it 20–30% above the printed capacity. Only break-in needs the printed
  capacity itself, because the charger sets its currents from it.
- Advanced settings per preset: charge voltage (e.g. 4.10 V for longer Li-ion
  life), end currents, rest between phases (separate rests after charging and
  discharging for cycle, refresh and break-in), −ΔV and trickle for NiMH,
  temperature and time limits, and a Li-ion restart voltage.
- **Export and import** presets as a JSON file (in the Presets window). Every value is
  checked on import, and a preview lets you keep both, replace or skip when you
  already have a preset with that name. Nothing changes until you press Save, which
  first copies your current presets to `presets-backup-<date>.json`.
- Cycle runs report the capacity measured during discharge ("1950 mAh out").
- **Curves:** the Curve button on a slot shows voltage, current, capacity (and
  temperature, if that sensor is enabled in Home Assistant) for the current or
  latest run, updating live. Touch or drag to read values at any moment. With
  integration 0.5.0+, a running slot's voltage comes from the charger's own memory
  (one sample a second early on, thinning to about every 16 s by the end of an
  hour-long run; HA polls every 5 s, or 10 s before 0.6.1), and that detail is kept in the saved run.
- **History:** every run from Home Assistant's recorded history, even ones that
  ran while the app was closed, with its result (Done, Stopped or the charger's
  error), final mAh and time, internal resistance and its curve. The charger zeroes its mAh counter
  when a run ends in an error; the history keeps the last reading before that.
- **Compare runs:** tick two to four runs in History and press Compare to see their
  curves over each other, all starting at 0:00. Each run has a letter and a dash pattern
  as well as a color.
- **Export CSV** saves the run you're looking at: seconds since the start, local time,
  and a column with its unit for each reading. Home Assistant only records changes, so a
  value is repeated until the next one.
- Finished runs are copied to `~/.local/share/mc5000-bench/runs/`, so they stay
  after Home Assistant purges old history (10 days by default). Open the app at
  least once within that window to keep every run.
- **Charger** button: the charger's own settings (screen backlight, screen timeout,
  keypress beep, alert beep, completion tone), changed through Home Assistant
  (integration 0.3.0+). It also shows the installed firmware and whether SkyRC has a
  newer one (integration 0.4.0+). Firmware installs from SkyRC's app: turn the
  charger's Connection switch off in Home Assistant first.
- **Check calibration** (in the Charger window): compare a slot's voltage with your own
  meter, which needs to show millivolts. The slot must be idle and its reading steady for
  35 seconds. Outside the charger's ±10 mV rating it asks for a second reading, then shows
  how to adjust the slot on the charger itself. The app never sends a calibration command.
  Checks are kept in `~/.local/share/mc5000-bench/calibration.json`.
- **Alerts when a run ends** come from Home Assistant, so they work with the app closed:
  see [Get told when a run ends](../README.md#get-told-when-a-run-ends).
- A USB-C readout in the header (power, voltage, current) while the charger's
  USB-C port is powering something.
- Stop per slot, Stop all, and a banner with a Reconnect button when Home
  Assistant's charger connection is paused for the SkyRC app.

## Install (Debian / Ubuntu)

```sh
sudo apt install pipx git libxcb-cursor0
pipx ensurepath
pipx install "git+https://github.com/fisherbln/skyrc-mc5000.git#subdirectory=bench"
mc5000-bench --install-desktop   # adds it to the app menu
```

Start it from the app menu or with `mc5000-bench` (`--fullscreen` to fill a
touch screen). Close it with the Close button at the top right or Ctrl+Q; F11
toggles full screen. Closing the app doesn't affect the charger. On first start it
asks for:

- **Address**: your Home Assistant URL, e.g. `http://192.168.1.20:8123`. Prefer the
  IP address (or a DNS name): `homeassistant.local` needs mDNS, which plain Debian
  installs don't resolve and which doesn't cross VLANs.
- **Access token**: in Home Assistant open your profile → Security →
  Long-lived access tokens → Create token.

Update later with `pipx upgrade mc5000-bench`.

## Files

Everything lives in `~/.config/mc5000-bench/`: `settings.json` (address and
token, readable only by you), `presets.json` (and `presets-backup-*.json`, made
before an import), `selection.json` (each slot's
chosen preset) and `results.json` (last run per slot).

## Development

```sh
cd bench
python3 -m venv .venv && .venv/bin/pip install -e . pytest
QT_QPA_PLATFORM=offscreen PYTHONPATH=tests .venv/bin/pytest
```

The tests run the app against a small fake Home Assistant (`tests/fakeha.py`).
