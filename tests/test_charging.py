"""Charging observations, reloads and cumulative energy on Home Assistant."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pleos_vehicle_data import async_remove_entry
from custom_components.pleos_vehicle_data.account import account_id
from custom_components.pleos_vehicle_data.charging import (
    CHARGE_NAMES, SESSION_EVENT, ChargingSessions, Sample, advance, charging_store,
)
from custom_components.pleos_vehicle_data.const import DOMAIN
from custom_components.pleos_vehicle_data.data import vehicle_id
from support import CAR, stamp


def report(minutes, soc, active=True, **fields):
    return {"timestamp": stamp(minutes), "charge": {
        "stateOfCharge": soc, "batteryCapacity": 233280, "plugin": "connected",
        "charging": active, "status": "charging" if active else "notCharging", **fields}}


async def test_sessions(hass: HomeAssistant, pleos_entry: MockConfigEntry, pleos_api: dict[str, AsyncMock], freezer):
    data = report(80, 67, False, remainTime=180)
    pleos_api["get"].side_effect = lambda path: data if path.endswith("/batteries") else None
    events = []
    hass.bus.async_listen(SESSION_EVENT, lambda event: events.append(event.data))
    assert await hass.config_entries.async_setup(pleos_entry.entry_id)
    await hass.async_block_till_done()
    car_id = vehicle_id(account_id(pleos_entry), CAR["vin"])
    registry = er.async_get(hass)
    battery_kw, charger_kw, current, last, battery, input_energy = [
        registry.async_get_entity_id("sensor", DOMAIN, car_id + "_" + key) for key in CHARGE_NAMES
    ]

    def value(entity):
        return float(hass.states.get(entity).state)

    async def poll(payload):
        data.update(payload)
        await pleos_entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    assert value(battery_kw) == value(charger_kw) == 0
    for entity in (battery_kw, charger_kw):
        attrs = hass.states.get(entity).attributes
        assert (attrs["unit_of_measurement"], attrs["device_class"], attrs["state_class"]) == (
            "kW", "power", "measurement")
    assert value(current) == value(battery) == value(input_energy) == 0
    assert hass.states.get(last).state == "unknown"
    assert hass.states.get(current).attributes["active"] is False
    for entity in (battery, input_energy):
        attrs = hass.states.get(entity).attributes
        assert (attrs["unit_of_measurement"], attrs["device_class"], attrs["state_class"]) == (
            "kWh", "energy", "total_increasing")
    await poll(report(70, 70, status="fastCharging"))
    assert hass.states.get(battery_kw).state == hass.states.get(charger_kw).state == "unknown"
    assert value(current) == pytest.approx(1.944)
    assert hass.states.get(current).attributes["active"]
    await poll(report(65, 69))
    await poll(report(60, 70))
    assert value(battery) == pytest.approx(1.944)
    await poll(report(71, 90))
    assert value(battery) == pytest.approx(1.944)
    await poll(report(55, 72))
    assert await hass.config_entries.async_reload(pleos_entry.entry_id)
    await hass.async_block_till_done()
    assert value(battery_kw) == 15.55 and value(charger_kw) == 17.28
    assert hass.states.get(battery_kw).attributes["interval_seconds"] == pytest.approx(300, abs=1)
    assert value(current) == pytest.approx(3.24)
    await poll(report(50, 75, False, plugin="disconnected"))
    assert value(battery_kw) == value(charger_kw) == 0
    assert value(current) == 0
    assert value(last) == value(battery) == pytest.approx(5.184)
    assert value(input_energy) == pytest.approx(5.76)
    assert len(events) == 1
    event = events[0]
    assert event["vehicle_id"] == car_id and event["device_id"]
    assert (event["start_soc"], event["end_soc"]) == (67, 75)
    assert event["duration_s"] == pytest.approx(1800, abs=2)
    assert event["input_energy_kwh"] == 5.76
    assert event["average_battery_power_kw"] == 10.37
    assert event["average_input_power_kw"] == 11.52
    assert event["ended_at"] == data["timestamp"]
    assert await hass.config_entries.async_reload(pleos_entry.entry_id)
    await hass.async_block_till_done()
    assert value(last) == pytest.approx(5.184)
    assert len(events) == 1

    # A new efficiency setting must never reprice previous gains.
    pleos_entry.runtime_data.options["charging_efficiency"] = 80
    await poll(report(40, 60))
    await poll(report(30, 70, False))
    assert value(last) == pytest.approx(6.48)
    assert value(battery) == pytest.approx(11.664)
    assert value(input_energy) == pytest.approx(13.86)
    assert len(events) == 2
    for bad in (report(20, None), report(19, 80, status="v2lOperating"), report(18, 80, batteryCapacity=None),
                report(17, 80, plugin="disconnected"), report(120, 90)):
        await poll(bad)
        assert hass.states.get(current).state == "unknown"
        assert hass.states.get(battery_kw).state == hass.states.get(charger_kw).state == "unknown"
        assert value(battery) == pytest.approx(11.664)
    assert await hass.config_entries.async_unload(pleos_entry.entry_id)
    await async_remove_entry(hass, pleos_entry)
    assert await charging_store(hass, pleos_entry.entry_id).async_load() is None


def test_boundaries():
    now = datetime.now(timezone.utc)

    def sample(hours, level, capacity=60, active=True):
        return Sample(at=(now - timedelta(hours=hours)).isoformat(), soc=level, capacity=capacity,
                      plugged=True, charging=active, odometer=1000)

    saved = advance(None, sample(60, 30), 90)
    saved = advance(saved, sample(59, 40), 90)
    assert saved["battery"] == 6
    for new in (sample(58, 80, 65), sample(20, 80)):
        changed = advance(saved, new, 90)
        assert changed["battery"] == 6 and changed["active"]["start_soc"] == 80
    driven = advance(saved, sample(58, 55, active=False) | {"odometer": 1005}, 90)
    assert driven["battery"] == 6 and driven["completed"]["interrupted"]
    assert driven["completed"]["end_soc"] == 40
    saved = advance(saved, sample(58, 42, active=False), 90)
    assert saved["battery"] == pytest.approx(7.2)
    saved = advance(saved, sample(55, 48, active=False), 90)
    assert saved["battery"] == pytest.approx(7.2)
    saved = advance(saved, sample(45, 55), 90)
    assert saved["active"]["start_soc"] == 55


async def test_bad_storage_and_retry(hass: HomeAssistant):
    tracker = ChargingSessions(hass, "fixture")
    tracker.store = AsyncMock()
    tracker.store.async_load.side_effect = [OSError(), {"bad": {}}, {"bad": {"sample": {}}}, "bad", None]
    car = {"vehicle": CAR, "sources": {"batteries": stamp()}, "readings": {
        "batteries_charge_" + key: {"value": value} for key, value in {
            "charging": "ON", "plugin": "ON", "status": "charging", "stateofcharge": 50, "batterycapacity": 60,
        }.items()}}
    for _ in range(4):
        await tracker.apply({"car": car}, 60, 90)
        assert tracker.saved is None
    tracker.store.async_save.assert_not_awaited()
    tracker.store.async_save.side_effect = [OSError(), None]
    cars = {"car": car, "other": {"vehicle": {"type": "HEV"}}}
    await tracker.apply(cars, 60, 0)
    await tracker.apply(cars, 60, 90)
    assert not tracker.saved
    await tracker.apply(cars, 60, 90)
    assert list(tracker.saved) == ["car"]
    await tracker.apply({}, 60, 90)
    assert list(tracker.saved) == ["car"]


async def test_separate_vehicles_and_retained_charge(hass: HomeAssistant):
    tracker = ChargingSessions(hass, "two_cars")

    def car(at, level, retained=False):
        return {"vehicle": CAR, "sources": {"batteries": at, "driving": at}, "readings": {
            "batteries_charge_charging": {"value": "ON"},
            "batteries_charge_plugin": {"value": "ON"},
            "batteries_charge_status": {"value": "charging"},
            "batteries_charge_stateofcharge": {"value": level, "attributes": {"last_known": retained}},
            "batteries_charge_batterycapacity": {"value": 50},
            "driving_odometer": {"value": 1000},
        }}

    await tracker.apply({"a": car(stamp(40), 50), "b": car(stamp(40), 10)}, 60, 90)
    await tracker.apply({"a": car(stamp(30), 75, True), "b": car(stamp(30), 30)}, 60, 90)
    assert tracker.saved["a"]["battery"] == 0
    assert tracker.saved["b"]["battery"] == 10
    await tracker.apply({"a": car(stamp(20), 60)}, 60, 80)
    assert tracker.saved["a"]["battery"] == 5
    assert tracker.saved["a"]["input_energy"] == pytest.approx(5 / 0.9)
    assert tracker.saved["b"]["battery"] == 10


def test_power_uses_vehicle_intervals_and_session_efficiency():
    from custom_components.pleos_vehicle_data.charging import publish_power

    now = datetime.now(timezone.utc)

    def sample(seconds, soc, **changes):
        return Sample(at=(now - timedelta(seconds=seconds)).isoformat(), soc=soc, capacity=64.8,
                      plugged=True, charging=True, odometer=100) | changes

    def powers(ledger, fresh=True):
        car = {"readings": {}}
        publish_power(car, ledger, fresh)
        return tuple(r["value"] for r in car["readings"].values())

    initial = advance(None, sample(3600, 67), 90)
    assert powers(initial) == (None, None)
    measured = advance(initial, sample(0, 77), 80)
    assert powers(measured) == (6.48, 7.2)
    assert powers(advance(measured, sample(0, 77), 80)) == (6.48, 7.2)
    assert powers(measured, fresh=False) == (None, None)
    assert powers(measured | {"interval_start": now.isoformat()}) == (None, None)
    assert powers(measured | {"interval_start": "invalid"}) == (None, None)
    for next_sample in (sample(3590, 68), sample(0, 67), sample(0, 65), sample(0, 77, odometer=102),
                        sample(0, 77, capacity=65)):
        assert powers(advance(initial, next_sample, 90)) == (None, None)
    dipped = advance(initial, sample(1800, 65), 90)
    assert powers(advance(dipped, sample(0, 70), 90)) == (None, None)
    old = advance(None, sample(3700, 67), 90)
    assert powers(advance(old, sample(0, 77), 90)) == (None, None)
    assert powers(advance(initial, sample(0, 77, charging=False), 90)) == (0, 0)


async def test_delayed_completion_after_reload(hass, pleos_entry, pleos_api, freezer):
    """Replay a delayed overnight stop with no intervening battery uploads."""
    freezer.move_to("2026-12-19T23:27:29Z")
    car_id = vehicle_id(account_id(pleos_entry), CAR["vin"])
    hass.config_entries.async_update_entry(pleos_entry, options={
        "battery_capacity_kwh": {car_id: 64.8}, "charging_efficiency": 90,
    })
    data = report(0, 90, remainTime=125, batteryCapacity=None, targetStateOfCharge={"standard": 100})
    data["timestamp"] = "2026-12-19T23:24:30Z"
    pleos_api["get"].side_effect = lambda path: data if path.endswith("/batteries") else None
    events = []
    hass.bus.async_listen(SESSION_EVENT, lambda event: events.append(event.data))
    assert await hass.config_entries.async_setup(pleos_entry.entry_id)
    await hass.async_block_till_done()
    freezer.move_to("2026-12-20T02:00:00Z")
    assert await hass.config_entries.async_reload(pleos_entry.entry_id)
    await hass.async_block_till_done()
    freezer.move_to("2026-12-20T07:43:05Z")
    data.update(report(0, 100, False, remainTime=0, batteryCapacity=None))
    data["timestamp"] = "2026-12-20T07:35:01.794Z"
    await pleos_entry.runtime_data.async_refresh()
    await pleos_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(events) == 1
    event = events[0]
    assert event["ended_at_estimated"] and not event["interrupted"]
    assert event["ended_at"] == "2026-12-20T01:29:30+00:00"
    assert event["reported_at"] == data["timestamp"]
    assert event["duration_s"] == 7500
    assert (event["average_battery_power_kw"], event["average_input_power_kw"]) == (3.11, 3.46)
    assert (event["battery_energy_kwh"], event["input_energy_kwh"]) == (6.48, 7.2)
    registry = er.async_get(hass)
    last = registry.async_get_entity_id("sensor", DOMAIN, car_id + "_last_charging_session_energy")
    assert hass.states.get(last).attributes["ended_at"] == event["ended_at"]
    total = registry.async_get_entity_id("sensor", DOMAIN, car_id + "_total_estimated_charging_input")
    assert float(hass.states.get(total).state) == 7.2
    assert await hass.config_entries.async_unload(pleos_entry.entry_id)


def test_forecast_boundaries():
    start = Sample(at=stamp(240), soc=60, capacity=65, plugged=True, charging=True, odometer=1,
                   completion=stamp(180), target=80)
    saved = advance(None, start, 90)
    stop = Sample(at=stamp(10), soc=80, capacity=65, plugged=True, charging=False, odometer=1)
    for change in ({"soc": 75}, {"soc": 90}, {"at": stamp(200)}, {"odometer": 5}):
        assert not advance(saved, stop | change, 90)["completed"]["ended_at_estimated"]
    revised = start | {"at": stamp(210), "completion": stamp(120), "soc": 65}
    newer = advance(saved, revised, 90)
    assert advance(newer, stop, 90)["completed"]["ended_at"] == revised["completion"]
    del revised["completion"]
    retained = advance(saved, revised, 90)
    assert advance(retained, stop, 90)["completed"]["ended_at"] == start["completion"]
    for change in ({"at": stamp(150)}, {"target": 90}):
        later = advance(saved, revised | change, 90)
        assert not advance(later, stop, 90)["completed"]["ended_at_estimated"]
    assert not advance(saved | {"completion": "invalid"}, stop, 90)["completed"]["ended_at_estimated"]
