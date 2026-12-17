"""Estimate EV consumption from matching battery and odometer reports."""

import logging
from datetime import datetime
from typing import Any, Literal, TypeGuard, TypedDict, cast

from homeassistant.core import HomeAssistant

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util.unit_conversion import DistanceConverter

from .const import DOMAIN
from .data import finite_number, reported_age
from .models import Reading, VehicleState
from .names import ENTITY_NAMES

LOGGER = logging.getLogger(__name__)
ECONOMY_KEY = "estimated_ev_consumption"
MIN_DISTANCE_KM = 10
MIN_SOC_DROP = 5
MAX_GAP_SECONDS = 24 * 60 * 60
type UsageKey = Literal["distance_km", "energy_used_kwh", "state_of_charge_drop"]
USAGE_FIELDS: tuple[UsageKey, ...] = ("distance_km", "energy_used_kwh", "state_of_charge_drop")


def battery_energy(current: dict[str, Reading]) -> dict[str, Reading]:
    """Estimate battery-side energy from one normalized snapshot before retention."""
    capacity = current.get("batteries_charge_batterycapacity", {})
    kwh = capacity.get("value")
    level = current.get("batteries_charge_stateofcharge", {}).get("value")
    if not finite_number(kwh) or not 0 < kwh <= 1000 or not finite_number(level):
        return {}

    attrs = {"estimated": True, "battery_capacity_kwh": kwh, "state_of_charge": level,
             "capacity_source": capacity.get("attributes", {}).get("capacity_source", "reported")}

    def estimate(key: str, percent: float) -> Reading:
        return {"name": ENTITY_NAMES["sensor"][key], "domain": "sensor", "device_class": "energy_storage",
                "unit_of_measurement": "kWh", "state_class": "measurement",
                "value": round(kwh * percent / 100, 2), "attributes": attrs.copy()}

    remaining = "remaining_battery_energy"
    result = {remaining: estimate(remaining, level)}
    for mode, field in (("ac", "standard"), ("dc", "quick")):
        target = current.get("batteries_charge_targetstateofcharge_" + field, {}).get("value")
        if finite_number(target):
            key = f"energy_to_{mode}_charge_limit"
            result[key] = estimate(key, max(0, target - level))
            result[key]["attributes"]["charge_limit"] = target
    return result


class Reported(TypedDict):
    reported_at: str


class Sample(Reported):
    km: float
    soc: float
    capacity: float


class Window(TypedDict):
    start: Sample
    last: Sample


class Totals(Reported):
    window_started_at: str
    distance_km: float
    energy_used_kwh: float
    state_of_charge_drop: float
    battery_capacity_kwh: float


class SavedEconomy(TypedDict, total=False):
    start: Sample
    last: Sample
    estimate: Window
    totals: Totals


def economy_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.economy")


def valid_sample(sample: object) -> TypeGuard[Sample]:
    return (isinstance(sample, dict) and reported_age(sample.get("reported_at")) is not None
            and all(finite_number(sample.get(key)) for key in ("km", "soc", "capacity"))
            and 0 <= sample["km"] <= 16777214 * 1.609344 and 0 <= sample["soc"] <= 100
            and 0 < sample["capacity"] <= 1000)


def sample_time(sample: Reported) -> datetime:
    return datetime.fromisoformat(sample["reported_at"].replace("Z", "+00:00"))


def valid_window(window: object) -> TypeGuard[Window]:
    if not isinstance(window, dict) or not all(valid_sample(window.get(key)) for key in ("start", "last")):
        return False
    start, last = cast(Sample, window["start"]), cast(Sample, window["last"])
    return (sample_time(start) <= sample_time(last) and start["capacity"] == last["capacity"]
            and start["km"] <= last["km"] and start["soc"] >= last["soc"])


def window_totals(window: Window) -> Totals:
    start, last = window["start"], window["last"]
    distance, drop = last["km"] - start["km"], start["soc"] - last["soc"]
    energy = last["capacity"] * drop / 100
    return {"window_started_at": start["reported_at"], "reported_at": last["reported_at"],
            "distance_km": distance, "energy_used_kwh": energy, "state_of_charge_drop": drop,
            "battery_capacity_kwh": last["capacity"]}


def valid_totals(totals: object) -> TypeGuard[Totals]:
    if not isinstance(totals, dict):
        return False
    return (all(reported_age(totals.get(key)) is not None for key in ("window_started_at", "reported_at"))
            and all(finite_number(totals.get(key)) for key in (*USAGE_FIELDS, "battery_capacity_kwh"))
            and totals["distance_km"] >= MIN_DISTANCE_KM and totals["state_of_charge_drop"] >= MIN_SOC_DROP
            and totals["energy_used_kwh"] > 0 and 0 < totals["battery_capacity_kwh"] <= 1000
            and finite_number(totals["energy_used_kwh"] / totals["distance_km"] * 100)
            and datetime.fromisoformat(totals["window_started_at"].replace("Z", "+00:00"))
            <= datetime.fromisoformat(totals["reported_at"].replace("Z", "+00:00")))


def consumption_reading(totals: Totals) -> Reading:
    ready = valid_totals(totals)
    attributes: dict[str, Any] = {
        "estimated": True, "aggregation": "since_installation", "last_known": False,
        **{key: round(totals[key], 3) for key in USAGE_FIELDS},
    }
    return {
        "name": "Estimated EV consumption", "domain": "sensor", "source": "batteries",
        "device_class": "energy_distance", "unit_of_measurement": "kWh/100km",
        "state_class": "measurement",
        "value": totals["energy_used_kwh"] / totals["distance_km"] * 100 if ready else None,
        "attributes": dict(totals) | attributes,
    }


def snapshot(car: VehicleState) -> Sample | None:
    """Never combine retained values or reports from different vehicle timestamps."""
    readings = car["readings"]
    for key, expected in (("batteries_charge_charging", "OFF"), ("batteries_charge_plugin", "OFF"),
                          ("batteries_charge_status", "not_charging")):
        if readings.get(key, {}).get("value") != expected:
            return None
    keys = ("driving_odometer", "batteries_charge_stateofcharge", "batteries_charge_batterycapacity")
    if any(key not in readings or readings[key].get("attributes", {}).get("last_known") for key in keys):
        return None
    battery_time, driving_time = (car["sources"].get(key) for key in ("batteries", "driving"))
    if reported_age(battery_time) is None or reported_age(driving_time) is None:
        return None
    if datetime.fromisoformat(cast(str, battery_time).replace("Z", "+00:00")) != datetime.fromisoformat(cast(str, driving_time).replace("Z", "+00:00")):
        return None
    odometer = readings["driving_odometer"]
    sample = {"reported_at": battery_time,
              "km": DistanceConverter.convert(cast(float, odometer["value"]), cast(str, odometer["unit_of_measurement"]), "km"),
              "soc": readings["batteries_charge_stateofcharge"]["value"],
              "capacity": readings["batteries_charge_batterycapacity"]["value"]}
    return sample if valid_sample(sample) else None


class EVEconomy:
    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self.store = economy_store(hass, entry_id)
        self.windows: dict[str, Window] | None = None
        self.estimates: dict[str, Window] = {}
        self.totals: dict[str, Totals] = {}
        self.dirty = False

    async def apply(self, cars: dict[str, VehicleState], stale_minutes: float) -> None:
        if self.windows is None:
            try:
                stored = await self.store.async_load()
            except (HomeAssistantError, OSError):
                LOGGER.warning("Could not load EV consumption; starting new estimates without overwriting saved data")
                self.store.make_read_only()
                stored = None
            self.windows = {}
            for car_id, window in (stored.items() if isinstance(stored, dict) else ()):
                if not isinstance(window, dict):
                    continue
                if valid_window(window):
                    self.windows[car_id] = {"start": window["start"], "last": window["last"]}
                # Older stores contain only the active window; recover its estimate if complete.
                estimate = window.get("estimate", window)
                if valid_window(estimate) and valid_totals(window_totals(estimate)):
                    self.estimates[car_id] = {"start": estimate["start"], "last": estimate["last"]}
                total = window.get("totals")
                if not valid_totals(total):
                    total = window_totals(self.estimates[car_id]) if car_id in self.estimates else None
                if total:
                    self.totals[car_id] = cast(Totals, dict(total))
                    self.dirty |= total != window.get("totals")
                    checkpoint = self.estimates.get(car_id)
                    if checkpoint and (sample_time(checkpoint["last"]) != sample_time(total)
                                       or any(window_totals(checkpoint)[key] > total[key] for key in USAGE_FIELDS)):
                        self.estimates.pop(car_id)
                        checkpoint = None
                    active = self.windows.get(car_id)
                    # A saved window overlapping totals needs its exact counting checkpoint.
                    if (active and sample_time(active["start"]) < sample_time(total)
                            and (not checkpoint or active["start"] != checkpoint["start"]
                                 or sample_time(active["last"]) < sample_time(total))):
                        self.windows.pop(car_id, None)

        kept: dict[str, Window] = {}
        estimates = {car_id: value for car_id, value in self.estimates.items()
                     if car_id in cars and cars[car_id]["vehicle"].get("type") == "EV"}
        totals = {car_id: cast(Totals, dict(value)) for car_id, value in self.totals.items()
                  if car_id in cars and cars[car_id]["vehicle"].get("type") == "EV"}
        for car_id, car in cars.items():
            if car["vehicle"].get("type") != "EV" or (current := snapshot(car)) is None:
                continue
            window = self.windows.get(car_id)
            if not window and car_id in totals and sample_time(current) <= sample_time(totals[car_id]):
                continue
            if window and sample_time(current) < sample_time(window["last"]):
                kept[car_id] = window
                continue
            if not window or current != window["last"]:
                # Repeated parked reports can keep an estimate, but stale new reports cannot build one.
                if cast(float, reported_age(current["reported_at"])) > stale_minutes * 60:
                    continue
                if window:
                    last = window["last"]
                    elapsed = (sample_time(current) - sample_time(last)).total_seconds()
                    distance = current["km"] - last["km"]
                    if (elapsed <= 0 or elapsed > MAX_GAP_SECONDS or distance < 0
                            or distance > 250 * elapsed / 3600 or current["soc"] > last["soc"]
                            or current["capacity"] != last["capacity"]
                            or (distance == 0 and current["soc"] != last["soc"])):
                        window = None
                window = {"start": window["start"] if window else current, "last": current}
            kept[car_id] = window
            usage = window_totals(window)
            reading = car["readings"][ECONOMY_KEY] = consumption_reading(usage)
            if reading["value"] is not None:
                previous = estimates.get(car_id)
                if previous != window:
                    counted = window_totals(previous) if previous and previous["start"] == window["start"] else None
                    if car_id in totals:
                        cumulative: dict[str, str | float] = {
                            "window_started_at": totals[car_id]["window_started_at"],
                            **{key: totals[car_id][key] + (usage[key] - (counted[key] if counted else 0))
                               for key in USAGE_FIELDS},
                        }
                        usage = cast(Totals, dict(usage) | cumulative)
                    totals[car_id] = usage
                    estimates[car_id] = {"start": cast(Sample, dict(window["start"])),
                                         "last": cast(Sample, dict(window["last"]))}
                car["readings"][ECONOMY_KEY] = consumption_reading(totals[car_id])
        for car_id, total in totals.items():
            if cars[car_id]["readings"].get(ECONOMY_KEY, {}).get("value") is None:
                reading = consumption_reading(total)
                reading["attributes"].update(last_known=True, data_stale=True)
                cars[car_id]["readings"][ECONOMY_KEY] = reading
        self.dirty |= kept != self.windows or estimates != self.estimates or totals != self.totals
        self.windows = kept
        self.estimates = estimates
        self.totals = totals
        if self.dirty:
            saved: dict[str, SavedEconomy] = {car_id: cast(SavedEconomy, kept.get(car_id, {}) | ({"estimate": estimates[car_id]} if car_id in estimates else {})
                     | ({"totals": totals[car_id]} if car_id in totals else {}))
                     for car_id in kept.keys() | estimates.keys() | totals.keys()}
            try:
                await self.store.async_save(saved)
            except OSError:
                LOGGER.warning("Could not save EV consumption; estimates may restart after reload")
            else:
                self.dirty = False
