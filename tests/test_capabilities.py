"""Availability of documented fields on each vehicle, without their values."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pleos_client import ApiError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pleos_vehicle_data.account import account_id
from custom_components.pleos_vehicle_data.capabilities import capabilities
from custom_components.pleos_vehicle_data.const import DOMAIN, ENDPOINT_NAMES
from custom_components.pleos_vehicle_data.data import vehicle_id
from custom_components.pleos_vehicle_data.diagnostics import async_get_device_diagnostics
from support import CAR, stamp


async def test_vehicle_capabilities(hass: HomeAssistant, pleos_entry: MockConfigEntry,
                                    pleos_api: dict[str, AsyncMock]):
    hass.config_entries.async_update_entry(pleos_entry, options={"location": False, "stale_minutes": 60})
    other = CAR | {"vin": "SYNTHETIC-CAR-002"}
    pleos_api["vehicles"].return_value = [CAR, other]
    battery = {"timestamp": stamp(90), "charge": {
        "stateOfCharge": 0, "plugin": "disconnected", "charging": False, "remainTime": 180,
        "batteryCapacity": None, "status": "invalid", "private": "SENSITIVE",
    }}
    status = {"timestamp": "invalid", "doors": [{"left": "locked", "right": "closed"}],
              "tire": [{"left": 20, "right": 21, "unit": "psi"}]}
    trip = {"trips": [{"triggerStartTime": stamp(120), "engine": {"rpm": [99999]},
                       "batteries": {"hv": {"voltage": [400, "null"]}}}]}

    def get(path):
        if other["vin"] in path:
            return None
        if path.endswith("/batteries"):
            return battery
        if path.endswith("/status"):
            return status
        if "/powertrains/data?" in path:
            return trip
        if path.endswith("/driving"):
            raise ApiError(503, "fixture_failure")
        return None

    pleos_api["get"].side_effect = get
    assert await hass.config_entries.async_setup(pleos_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    car_id = vehicle_id(account_id(pleos_entry), CAR["vin"])
    entity = registry.async_get_entity_id("sensor", DOMAIN, car_id + "_vehicle_capabilities")
    state = hass.states.get(entity)
    assert registry.async_get(entity).entity_category == "diagnostic"
    attrs = state.attributes
    fields = attrs["capabilities"]
    assert set(fields) == set(ENDPOINT_NAMES.values())
    charge = fields["Battery charging"]
    assert charge["Battery capacity"] == "null"
    assert charge["Charging status"] == "invalid"
    assert charge["Charging"] == charge["Battery level"] == "reported"
    assert charge["Charge time remaining"] == "suppressed"
    assert charge["AC charge limit"] == "missing"
    assert fields["Location"]["Latitude"] == "disabled"
    assert fields["Driving status"]["Odometer"] == "error"
    assert fields["Powertrain trips"]["Traction battery voltage"] == "null"
    assert fields["Powertrain trips"]["Engine speed"] == "rejected"
    assert fields["Powertrain status"]["EV range"] == "no_data"
    assert fields["Vehicle status"]["Front left door"] == "reported"
    assert attrs["endpoint_status"]["Battery charging"] == "stale"
    assert attrs["endpoint_status"]["Vehicle status"] == "invalid_timestamp"
    assert int(state.state) == sum(v == "reported" for group in fields.values() for v in group.values())
    assert hass.states.get(registry.async_get_entity_id(
        "sensor", DOMAIN, vehicle_id(account_id(pleos_entry), other["vin"]) + "_vehicle_capabilities")).state == "0"
    assert all(s not in json.dumps(dict(attrs)) for s in ("SENSITIVE", "private", CAR["vin"], "99999", "400"))
    device = SimpleNamespace(identifiers={(DOMAIN, car_id)})
    diagnostics = await async_get_device_diagnostics(hass, pleos_entry, device)
    assert diagnostics["car"]["readings"]["vehicle_capabilities"]["attributes"]["capabilities"] == fields

    coordinator = pleos_entry.runtime_data
    car = coordinator.data["cars"][car_id]
    car["readings"]["batteries_charge_batterycapacity"] = {
        "domain": "sensor", "source": "batteries", "value": 64.8, "attributes": {"capacity_source": "configured"}}
    configured = capabilities(car, 60)
    assert configured["attributes"]["capabilities"]["Battery charging"]["Battery capacity"] == "configured"
    assert configured["attributes"]["configured_inputs"] == {"Battery charging: Battery capacity": "null"}
    assert configured["value"] == int(state.state)

    # A rejected value beyond the diagnostic example limit still has a field status.
    battery["charge"] = {"targetStateOfCharge": {f"field{i}": 999 for i in range(7)}, "batteryCapacity": -1}
    status.update(timestamp=stamp(), tire=[{"left": 31, "unit": "psi"}])
    await coordinator.async_refresh()
    assert hass.states.get(entity).attributes["capabilities"]["Battery charging"]["Battery capacity"] == "rejected"
    status.update(timestamp=stamp(), tire=[])
    await coordinator.async_refresh()
    updated = hass.states.get(entity).attributes
    assert updated["capabilities"]["Vehicle status"]["Front left tyre pressure"] == "missing"
    assert "Vehicle status: Front left tyre pressure" in updated["retained_fields"]
    assert updated["capabilities"]["Powertrain trips"] == fields["Powertrain trips"]
    assert await hass.config_entries.async_unload(pleos_entry.entry_id)


async def test_vehicle_warnings(hass, pleos_entry, pleos_api):
    status = {"timestamp": stamp(90), "warnings": ["tirePressureLow", "tirePressureRearLeft", "UNMAPPED"],
              "tire": [{"left": None, "right": None}]}
    pleos_api["vehicles"].return_value = [CAR]
    pleos_api["get"].side_effect = lambda path: status if path.endswith("/status") else None
    assert await hass.config_entries.async_setup(pleos_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = pleos_entry.runtime_data
    car_id = vehicle_id(account_id(pleos_entry), CAR["vin"])
    entity = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, car_id + "_vehicle_capabilities")
    attrs = hass.states.get(entity).attributes
    flags = attrs["vehicle_warnings"]
    assert len(flags) == 15
    assert flags["Tyre pressure warning"] == flags["Rear left tyre pressure warning"] == "active"
    assert flags["Front left tyre pressure warning"] == "inactive"
    assert "Low fuel warning" not in flags and "Engine oil warning" not in flags
    assert attrs["unmapped_warning_count"] == 1 and "UNMAPPED" not in str(attrs)
    assert attrs["warnings_reported_at"] == status["timestamp"]
    assert attrs["endpoint_status"]["Vehicle status"] == "stale"
    assert attrs["capabilities"]["Vehicle status"]["Front left tyre pressure"] == "null"
    assert hass.states.get(entity).state == "1"
    status.update(timestamp=stamp(), warnings=[])
    await coordinator.async_refresh()
    assert set(hass.states.get(entity).attributes["vehicle_warnings"].values()) == {"inactive"}
    car = coordinator.data["cars"][car_id]
    petrol = car | {"vehicle": CAR | {"type": "ICE"}}
    assert len(capabilities(petrol, 60)["attributes"]["vehicle_warnings"]) == 17
    for sample in ({"timestamp": stamp()}, {"timestamp": stamp(), "warnings": None},
                   {"timestamp": stamp(), "warnings": [42]}, {"timestamp": "invalid", "warnings": []}):
        status.clear()
        status.update(sample)
        await coordinator.async_refresh()
        attrs = hass.states.get(entity).attributes
        assert set(attrs["vehicle_warnings"].values()) == {"unknown"}
        assert attrs["warnings_reported_at"] is None
    assert await hass.config_entries.async_unload(pleos_entry.entry_id)
