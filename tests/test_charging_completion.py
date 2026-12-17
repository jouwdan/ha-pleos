"""Estimated finish times from a single battery snapshot on a real HA platform."""

from datetime import datetime, timedelta, timezone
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


async def test_charging_completion(hass: HomeAssistant, pleos_entry: MockConfigEntry,
                                   pleos_api: dict[str, AsyncMock], freezer):
    active = {"plugin": "connected", "charging": True, "status": "charging", "remainTime": 180}
    report = {"timestamp": stamp(), "charge": active | {"status": "notCharging", "charging": False}}
    pleos_api["get"].side_effect = lambda path: report if path.endswith("/batteries") else None
    assert await hass.config_entries.async_setup(pleos_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = pleos_entry.runtime_data
    car_id = vehicle_id(account_id(pleos_entry), CAR["vin"])
    registry = er.async_get(hass)
    entity = registry.async_get_entity_id("sensor", DOMAIN, car_id + "_estimated_charging_completion")
    duration = registry.async_get_entity_id("sensor", DOMAIN, car_id + "_batteries_charge_remaintime")
    assert hass.states.get(entity).state == "unknown"
    assert float(hass.states.get(duration).state) == 180

    for status in ("charging", "fastCharging", "wirelessCharging"):
        start = (dt_util.utcnow() - timedelta(minutes=10)).astimezone(timezone(timedelta(hours=5, minutes=30)))
        report.update(timestamp=start.isoformat(), charge=active | {"status": status})
        await coordinator.async_refresh()
        state = hass.states.get(entity)
        assert state.attributes["device_class"] == "timestamp"
        assert state.attributes["estimated"] is True
        assert datetime.fromisoformat(state.state) == (start + timedelta(minutes=180)).replace(microsecond=0)
        freezer.tick(timedelta(seconds=30))
        await coordinator.async_refresh()
        assert hass.states.get(entity).state == state.state

    for change in ({"status": "reservedCharging"}, {"status": "notCharging"}, {"status": "v2lOperating"},
                   {"status": None}, {"charging": False}, {"charging": None}, {"plugin": "disconnected"},
                   {"remainTime": None}, {"remainTime": 0}, {"remainTime": -1}, {"remainTime": 65536}):
        report.update(timestamp=stamp(), charge=active | change)
        await coordinator.async_refresh()
        assert hass.states.get(entity).state == "unknown", change

    for timestamp, minutes in ((None, 5), ("invalid", 5), (stamp(-10), 5), (stamp(91), 180), (stamp(10), 5)):
        report.update(timestamp=timestamp, charge=active | {"remainTime": minutes})
        await coordinator.async_refresh()
        assert hass.states.get(entity).state == "unknown"

    # The first deadline is completion, the second is the entry's 90-minute stale threshold.
    for minutes_old, remaining in ((0, 1), (89, 180)):
        report.update(timestamp=stamp(minutes_old), charge=active | {"remainTime": remaining})
        await coordinator.async_refresh()
        assert hass.states.get(entity).state != "unknown"
        freezer.tick(timedelta(minutes=2))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        assert hass.states.get(entity).state == "unknown"

    report.update(timestamp=stamp(), charge=active)
    await coordinator.async_refresh()
    pleos_api["get"].side_effect = ApiError(503, "fixture_failure")
    await coordinator.async_refresh()
    assert hass.states.get(entity).state == "unavailable"
    assert await hass.config_entries.async_unload(pleos_entry.entry_id)
