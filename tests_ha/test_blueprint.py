"""The "run finished or failed" blueprint, run by Home Assistant itself."""
from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.components import automation
from homeassistant.components.blueprint import models
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml_dict
from pytest_homeassistant_custom_component.common import async_capture_events

ROOT = Path(__file__).parent.parent
PATH = "skyrc_mc5000/run_finished.yaml"
FILE = ROOT / "blueprints" / "automation" / PATH
SENSORS = [f"sensor.mc5000_slot_{n}_last_result" for n in (1, 2, 3, 4)]
RUN = {"capacity": 1777, "elapsed": 35504, "battery_type": "nimh", "operation": "cycle",
       "started": "2026-01-01T00:00:00+00:00", "ended": "2026-01-01T09:51:44+00:00"}
TELL = [{"event": "told", "event_data": {"title": "{{ title }}", "message": "{{ message }}",
                                         "slot": "{{ slot }}", "kind": "{{ kind }}"}}]


def blueprint() -> models.Blueprint:
    return models.Blueprint(load_yaml_dict(str(FILE)), path=PATH, expected_domain="automation",
                            schema=automation.config.AUTOMATION_BLUEPRINT_SCHEMA)


@pytest.fixture
async def setup(hass: HomeAssistant, monkeypatch):
    async def get(_self, _path):
        return blueprint()

    monkeypatch.setattr(models.DomainBlueprints, "async_get_blueprint", get)

    async def go(**inputs):
        assert await async_setup_component(hass, "automation", {"automation": {
            "id": "told", "alias": "Told",
            "use_blueprint": {"path": PATH, "input": {"results": SENSORS, **inputs}}}})
        await hass.async_block_till_done()
        assert hass.states.get("automation.told").state == "on"
        return async_capture_events(hass, "told")

    return go


async def end_run(hass: HomeAssistant, slot: int, outcome: str, **changes) -> None:
    hass.states.async_set(SENSORS[slot - 1], outcome, {**RUN, **changes})
    await hass.async_block_till_done()


def test_blueprint_is_valid():
    found = blueprint()
    assert set(found.inputs) == {"results", "outcomes", "notify"}
    assert found.validate() is None


async def test_tells_how_a_run_ended(hass: HomeAssistant, setup) -> None:
    for sensor in SENSORS:
        hass.states.async_set(sensor, "unknown")
    told = await setup(notify=TELL)
    await end_run(hass, 3, "done")
    assert told[0].data == {"title": "Slot 3 finished", "slot": 3, "kind": "finished",
                            "message": "Done · NiMH cycle · 1777 mAh · 9 h 51 min"}
    # The same result again is still a new run.
    await end_run(hass, 3, "done", ended="2026-01-02T09:00:00+00:00")
    assert len(told) == 2
    await end_run(hass, 1, "connection_break", capacity=None, elapsed=None, operation="breakin",
                  battery_type="liion")
    assert told[2].data["title"] == "Slot 1 failed"
    assert told[2].data["message"] == "Connection break · Li-ion break-in"
    await end_run(hass, 2, "capacity_limit")
    assert told[3].data["kind"] == "failed"
    assert told[3].data["message"].startswith("Stopped at the capacity limit")
    await end_run(hass, 4, "stopped")  # off unless asked for
    assert len(told) == 4


async def test_only_what_was_asked_for(hass: HomeAssistant, setup) -> None:
    for sensor in SENSORS:
        hass.states.async_set(sensor, "unknown")
    told = await setup(outcomes=["stopped"], notify=TELL)
    await end_run(hass, 1, "done")
    await end_run(hass, 1, "stopped", ended="2026-01-02T00:00:00+00:00")
    assert [e.data["title"] for e in told] == ["Slot 1 was stopped"]


async def test_quiet_when_old_results_come_back(hass: HomeAssistant, setup) -> None:
    told = await setup(notify=TELL)
    await end_run(hass, 1, "done")  # Home Assistant restarted: the sensor appears again
    hass.states.async_set(SENSORS[0], "unavailable", {"restored": True})  # reload
    await hass.async_block_till_done()
    await end_run(hass, 1, "done")
    # The program sensor changing something else says nothing about a new run.
    await end_run(hass, 1, "done", capacity=1778)
    assert told == []
    await end_run(hass, 1, "done", ended="2026-01-03T00:00:00+00:00")
    assert len(told) == 1


async def test_shows_a_notification_by_default(hass: HomeAssistant, setup) -> None:
    from homeassistant.components.persistent_notification import _async_get_or_create_notifications

    assert await async_setup_component(hass, "persistent_notification", {})
    hass.states.async_set(SENSORS[1], "done", {**RUN, "ended": "2025-12-31T00:00:00+00:00"})
    await setup()
    await end_run(hass, 2, "done")
    (note,) = _async_get_or_create_notifications(hass).values()
    assert note["title"] == "Slot 2 finished" and "1777 mAh" in note["message"]
