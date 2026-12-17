"""Four-door lock summary through the Home Assistant binary sensor platform."""

from datetime import timedelta
from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pleos_client import ApiError
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.pleos_vehicle_data.account import account_id
from custom_components.pleos_vehicle_data.const import DOMAIN
from custom_components.pleos_vehicle_data.data import vehicle_id
from support import CAR, stamp


async def test_door_lock(hass: HomeAssistant, pleos_entry: MockConfigEntry, pleos_api: dict[str, AsyncMock], freezer):
    """Never infer locked from incomplete, mixed, historical or stale reports."""
    locked = {"left": "locked", "right": "locked"}
    report = {"timestamp": stamp(89), "doors": [locked, locked]}
    pleos_api["get"].side_effect = lambda path: report if path.endswith("/status") else None
    assert await hass.config_entries.async_setup(pleos_entry.entry_id)
    await hass.async_block_till_done()
    car_id = vehicle_id(account_id(pleos_entry), CAR["vin"])
    registry = er.async_get(hass)
    entity = registry.async_get_entity_id("binary_sensor", DOMAIN, car_id + "_door_lock")
    state = hass.states.get(entity)
    assert state.state == "off"
    assert state.attributes["device_class"] == "lock"
    assert state.attributes["doors_not_confirmed_locked"] == []
    assert state.attributes["reported_at"] == report["timestamp"]

    # Expire before the next 15-minute poll, even without another report.
    freezer.tick(timedelta(minutes=2))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "unknown"

    coordinator = pleos_entry.runtime_data
    for rows, expected, unconfirmed in (
        ([locked, {"left": "closed", "right": "locked"}], "unknown", ["rear_left"]),
        ([locked], "unknown", ["rear_left", "rear_right"]),
        ([{"right": "invalid", "left": "locked"}, locked], "unknown", ["front_right"]),
        ([{"right": "open"}, locked], "on", ["front_left", "front_right"]),
        ([locked, locked], "off", []),
    ):
        report.update(timestamp=stamp(), doors=rows)
        await coordinator.async_refresh()
        state = hass.states.get(entity)
        assert state.state == expected
        assert state.attributes["doors_not_confirmed_locked"] == unconfirmed
    for invalid in ({"timestamp": stamp(91)}, {"timestamp": None}, {"timestamp": stamp(), "doors": []}):
        report.update(invalid)
        await coordinator.async_refresh()
        assert hass.states.get(entity).state == "unknown"

    report.update(timestamp=stamp(), doors=[locked, locked])
    await coordinator.async_refresh()
    assert hass.states.get(entity).state == "off"
    pleos_api["get"].side_effect = ApiError(503, "fixture_failure")
    await coordinator.async_refresh()
    assert hass.states.get(entity).state == "unavailable"
    assert await hass.config_entries.async_unload(pleos_entry.entry_id)
